"""
Hybrid Retrieval Engine

Combines keyword-based (BM25-style) and semantic vector search
using Reciprocal Rank Fusion (RRF) for optimal retrieval.
"""
import itertools
import re
from concurrent.futures import ThreadPoolExecutor
from typing import List, Tuple, Dict, Optional
from sqlalchemy import text, func
from sqlalchemy.orm import Session, defer

from app.models import Chunk
from .embeddings import get_embedding_model

# Runs query embeddings alongside the keyword search (see retrieve). Shared
# and long-lived so each query does not pay for spawning a thread.
_EMBED_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="query-embed")

# Phrases signalling the query wants a count/enumeration across a whole
# topic ("how many teachers", "list all departments") rather than a single
# fact. These need many more chunks than the usual top-5/10, since the
# answer is scattered across a document instead of living in one place.
AGGREGATION_PATTERNS = re.compile(
    r'\bhow many\b|\blist all\b|\blist every\b|\ball the (departments|programs|'
    r'programmes|teachers|faculty|professors|scholarships)\b|\bwhat are all\b|'
    r'\btotal number of\b|\bnames? of all\b|\benumerate\b',
    re.IGNORECASE
)


# How many chunks an aggregation query is allowed to put in front of the LLM.
#
# This is a latency budget, not a retrieval-quality knob. Measured on gpt-4o,
# generation time scales close to linearly with prompt size, and the broad path
# was sending 40 chunks / ~17.7k tokens to produce a ~58-token answer:
#
#     40 chunks (~17.7k tok)  ->  32.2 s median
#     25 chunks (~11.0k tok)  ->  18.9 s median
#     15 chunks (~ 6.1k tok)  ->  11.6 s median
#
# 20 was chosen after measuring entity recall - the fraction of the answer's
# distinct entities (department names, society names) named anywhere in the
# retrieved chunks - against the budget, on a gold set built from the corpus:
#
#     budget        "list all departments"   "departments in faculty of science"
#        10                    0/24                        4/24
#        20                    2/24                        7/24
#        40                    2/24                        9/24
#        60                    5/24                       11/24
#
# Recall never plateaus, but it never gets good either: even 60 chunks - three
# times the latency of 20 - reaches under half the departments. Raising the
# budget is not what makes enumeration questions work, so it is not worth
# paying 32 s for. Answering those properly needs retrieval that sweeps
# section headers rather than ranking chunks by similarity to the query;
# until that exists, 20 buys most of the available recall at a third of the cost.
BROAD_CHUNK_BUDGET = 20

# Multiplier on the per-arm fetch before de-duplication. The corpus carries the
# morning and evening prospectuses separately and they repeat whole department
# write-ups verbatim, so a plain top-20 routinely spent several of its slots on
# the same text. Over-fetching and then dropping the repeats fills those slots
# with new material instead, at no cost to the prompt - the budget above is
# unchanged, only what gets into it.
BROAD_OVERFETCH = 3


def _dedupe_key(chunk: Chunk) -> str:
    """Near-duplicate key for a chunk: normalized opening of its content.

    The prospectuses are published in morning and evening editions that repeat
    department write-ups word for word, so the same text reaches retrieval
    under several ids.
    """
    return re.sub(r'\W+', ' ', (chunk.content or '')).strip().lower()[:200]


def is_aggregation_query(query: str) -> bool:
    """Detect count/enumeration questions that need broad, not top-k, retrieval."""
    return bool(AGGREGATION_PATTERNS.search(query))


class HybridRetriever:
    """
    Hybrid retrieval combining keyword and semantic search.
    
    Uses Reciprocal Rank Fusion (RRF) to merge results from:
    1. PostgreSQL full-text search (keyword/BM25-style)
    2. Vector similarity search (semantic)
    """
    
    def __init__(
        self,
        top_k: int = 20,
        rrf_k: int = 60,
        keyword_weight: float = 0.5,
        semantic_weight: float = 0.5
    ):
        """
        Initialize the hybrid retriever.
        
        Args:
            top_k: Number of results to return after fusion
            rrf_k: RRF constant (higher = more weight to rank position)
            keyword_weight: Weight for keyword search scores
            semantic_weight: Weight for semantic search scores
        """
        self.top_k = top_k
        self.rrf_k = rrf_k
        self.keyword_weight = keyword_weight
        self.semantic_weight = semantic_weight
        self.embedding_model = get_embedding_model()
    
    def retrieve(
        self,
        query: str,
        db: Session,
        top_k: Optional[int] = None,
        use_hybrid: bool = True,
        broad: bool = False
    ) -> List[Tuple[Chunk, float, Dict]]:
        """
        Retrieve relevant chunks for a query.

        Args:
            query: Search query
            db: Database session
            top_k: Override default top_k
            use_hybrid: Use hybrid search (True) or semantic-only (False)
            broad: For count/enumeration questions ("how many teachers", "list
                all departments") - returns many more chunks via keyword search
                alone, since the answer is scattered across a document rather
                than concentrated in the few chunks top-k retrieval targets.

        Returns:
            List of tuples: (Chunk, score, metadata)
        """
        top_k = top_k or self.top_k

        if broad:
            return self._broad_search(query, db, top_k=BROAD_CHUNK_BUDGET)

        if use_hybrid:
            # The query embedding is a network call to Gemini (~0.5-1 s) and
            # the keyword search is a database round trip; neither needs the
            # other, so they overlap. Only the embedding goes to the worker
            # thread - the Session is not thread-safe, so both SQL queries
            # stay on this thread.
            embedding_future = _EMBED_POOL.submit(self.embedding_model.encode_query, query)
            keyword_results = self._keyword_search(query, db, top_k=top_k * 2)
            semantic_results = self._semantic_search(
                query, db, top_k=top_k * 2, query_embedding=embedding_future.result()
            )

            # Fuse results using RRF
            fused_results = self._reciprocal_rank_fusion(
                keyword_results,
                semantic_results,
                top_k=top_k
            )
        else:
            # Semantic-only search
            semantic_results = self._semantic_search(query, db, top_k=top_k)
            fused_results = [
                (chunk, score, {"source": "semantic", "rank": i + 1})
                for i, (chunk, score) in enumerate(semantic_results)
            ]
        
        return fused_results
    
    def _broad_search(
        self,
        query: str,
        db: Session,
        top_k: int
    ) -> List[Tuple[Chunk, float, Dict]]:
        """
        Recall-oriented retrieval for count/enumeration questions.

        Takes the union of keyword and semantic top-k rather than RRF-fusing
        them: fusion is tuned to surface the single best-matching chunk,
        which is the wrong goal for an aggregation question that needs every
        chunk touching the topic. Keyword search alone isn't enough either -
        ts_rank scores by term frequency within a chunk, so a generic word
        like "department" (present in nearly every chunk of a
        department-organized prospectus) can outrank a chunk that mentions
        the specific department only once; semantic search isn't fooled by
        that since it matches on meaning, not word counts.
        """
        pool = top_k * BROAD_OVERFETCH
        keyword_results = self._keyword_search(query, db, top_k=pool)
        semantic_results = self._semantic_search(query, db, top_k=pool)

        # Interleave rather than concatenate: whatever cap the caller applies
        # downstream (e.g. max_chunks to the LLM) must not exhaust one signal
        # before the other gets a chance - keyword and semantic each surface
        # results the other misses (see docstring above).
        seen_ids = set()
        seen_text = set()
        merged = []
        interleaved = itertools.chain.from_iterable(
            itertools.zip_longest(keyword_results, semantic_results, fillvalue=(None, 0.0))
        )
        for chunk, _ in interleaved:
            if chunk is None or chunk.id in seen_ids:
                continue
            seen_ids.add(chunk.id)

            # Skip text already in the result. Keyed on a normalized prefix of
            # the content, not on the section header: 652 of 781 chunks share a
            # header with a chunk carrying different text (headers repeat across
            # every continuation of a section), so a header key would silently
            # drop the body of each section and keep only its opening.
            key = _dedupe_key(chunk)
            if key in seen_text:
                continue
            seen_text.add(key)

            merged.append(chunk)
            if len(merged) >= top_k:
                break

        # Stop at top_k, however large the pool above was: the caller can only
        # put its budget in front of the LLM, and the extra rows cost wire time.
        return [
            (chunk, 1.0, {"source": "broad", "rank": i + 1})
            for i, chunk in enumerate(merged)
        ]

    def _keyword_search(
        self,
        query: str,
        db: Session,
        top_k: int = 40
    ) -> List[Tuple[Chunk, float]]:
        """
        Perform keyword-based full-text search using PostgreSQL FTS.

        Terms are OR-matched (any term can hit) and ranked by ts_rank, which
        favors chunks matching more terms - plainto_tsquery ANDs every term,
        which made keyword search return nothing unless a chunk happened to
        contain every single word of a multi-word natural-language query.

        Matches against the stored, generated chunks.content_tsv column rather
        than calling to_tsvector() on Chunk.content inline. The inline form
        cannot use an index, so every query re-tokenized the entire table.
        """
        search_terms = [re.sub(r'\W', '', t) for t in query.split() if len(t) > 2]
        search_terms = [t for t in search_terms if t]
        if not search_terms:
            return []

        tsquery = func.to_tsquery('english', ' | '.join(search_terms))
        results = db.query(
            Chunk,
            # Normalization flag 1 divides the rank by 1 + log(chunk length).
            # Unnormalized ts_rank let long chunks that merely repeat a generic
            # term ("computer", "department") outrank the chunk actually about
            # the query, and RRF then dragged hybrid below semantic-only. On
            # the eval set this took keyword Recall@5 from 0.76 to 0.89 and
            # hybrid MRR from 0.70 to 0.83 (semantic-only: 0.78).
            func.ts_rank(Chunk.content_tsv, tsquery, 1).label('score')
        ).options(
            # The embedding vector is the bulk of a chunk row's bytes and
            # nothing downstream of retrieval reads it - ranking happens
            # server-side. Leaving it in the select list dominated retrieval
            # time.
            defer(Chunk.embedding)
        ).filter(
            Chunk.content_tsv.op('@@')(tsquery)
        ).order_by(text('score DESC')).limit(top_k).all()
        return [(chunk, float(score)) for chunk, score in results]

    def _semantic_search(
        self,
        query: str,
        db: Session,
        top_k: int = 40,
        query_embedding=None,
    ) -> List[Tuple[Chunk, float]]:
        """Perform semantic vector similarity search using pgvector cosine distance.

        `query_embedding` lets the caller compute the embedding concurrently
        with other work; it is computed here when not given."""
        if query_embedding is None:
            query_embedding = self.embedding_model.encode_query(query)

        distance = Chunk.embedding.cosine_distance(query_embedding)
        results = db.query(Chunk, distance.label('distance')).options(
            # Deferred for payload, not for correctness: the distance is
            # computed by Postgres, so the vector itself never needs to cross
            # the wire. See the note in _keyword_search.
            defer(Chunk.embedding)
        ).filter(
            Chunk.embedding.isnot(None)
        ).order_by(distance).limit(top_k).all()

        return [(chunk, 1.0 - float(dist)) for chunk, dist in results]
    
    def _reciprocal_rank_fusion(
        self,
        keyword_results: List[Tuple[Chunk, float]],
        semantic_results: List[Tuple[Chunk, float]],
        top_k: int
    ) -> List[Tuple[Chunk, float, Dict]]:
        """
        Fuse results from keyword and semantic search using RRF.
        
        RRF Formula: score = sum(1 / (k + rank)) for each result
        
        Args:
            keyword_results: Results from keyword search
            semantic_results: Results from semantic search
            top_k: Number of final results to return
            
        Returns:
            Fused and re-ranked results with metadata
        """
        # Track scores and ranks for each chunk
        chunk_scores: Dict[str, float] = {}
        chunk_metadata: Dict[str, Dict] = {}
        chunk_map: Dict[str, Chunk] = {}
        
        # Score keyword results
        for rank, (chunk, score) in enumerate(keyword_results):
            chunk_id = str(chunk.id)
            rrf_score = 1.0 / (self.rrf_k + rank + 1)
            
            if chunk_id not in chunk_scores:
                chunk_scores[chunk_id] = 0
                chunk_metadata[chunk_id] = {
                    "keyword_rank": rank + 1,
                    "keyword_score": score,
                    "source": "hybrid"
                }
                chunk_map[chunk_id] = chunk
            
            chunk_scores[chunk_id] += self.keyword_weight * rrf_score
            chunk_metadata[chunk_id]["rrf_score"] = chunk_scores[chunk_id]
        
        # Score semantic results
        for rank, (chunk, score) in enumerate(semantic_results):
            chunk_id = str(chunk.id)
            rrf_score = 1.0 / (self.rrf_k + rank + 1)
            
            if chunk_id not in chunk_scores:
                chunk_scores[chunk_id] = 0
                chunk_metadata[chunk_id] = {
                    "semantic_rank": rank + 1,
                    "semantic_score": score,
                    "source": "hybrid"
                }
                chunk_map[chunk_id] = chunk
            else:
                chunk_metadata[chunk_id]["semantic_rank"] = rank + 1
                chunk_metadata[chunk_id]["semantic_score"] = score
            
            chunk_scores[chunk_id] += self.semantic_weight * rrf_score
            chunk_metadata[chunk_id]["rrf_score"] = chunk_scores[chunk_id]
        
        # Sort by fused score
        sorted_chunks = sorted(
            chunk_scores.items(),
            key=lambda x: x[1],
            reverse=True
        )[:top_k]
        
        # Build final results
        final_results = []
        for final_rank, (chunk_id, score) in enumerate(sorted_chunks):
            chunk = chunk_map[chunk_id]
            metadata = chunk_metadata[chunk_id]
            metadata["final_rank"] = final_rank + 1
            metadata["final_score"] = score
            
            final_results.append((chunk, score, metadata))
        
        return final_results


def get_retriever() -> HybridRetriever:
    """Get a configured hybrid retriever instance."""
    from app.core.config import settings

    return HybridRetriever(
        top_k=settings.RETRIEVAL_TOP_K,
        rrf_k=settings.RRF_K,
        keyword_weight=settings.RRF_WEIGHT_KEYWORD,
        semantic_weight=settings.RRF_WEIGHT_SEMANTIC
    )
