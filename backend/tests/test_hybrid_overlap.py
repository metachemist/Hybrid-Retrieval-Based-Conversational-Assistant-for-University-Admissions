"""
The query embedding runs concurrently with the keyword search (no DB/network).
"""
import threading
import time

import numpy as np

from app.services.retrieval.hybrid_retriever import HybridRetriever


def test_embedding_overlaps_keyword_search_and_is_reused():
    retriever = HybridRetriever.__new__(HybridRetriever)
    main = threading.current_thread()
    seen = {}

    class FakeEmbedder:
        def encode_query(self, query):
            seen["embed_thread"] = threading.current_thread()
            time.sleep(0.3)
            return np.ones(3)

    def keyword(query, db, top_k):
        seen["keyword_thread"] = threading.current_thread()
        time.sleep(0.3)
        return []

    def semantic(query, db, top_k, query_embedding=None):
        seen["semantic_thread"] = threading.current_thread()
        seen["embedding"] = query_embedding
        return []

    retriever.embedding_model = FakeEmbedder()
    retriever.top_k = 5
    retriever._keyword_search = keyword
    retriever._semantic_search = semantic
    retriever._reciprocal_rank_fusion = lambda k, s, top_k: []

    start = time.time()
    retriever.retrieve("fee kitni hai", db=None)
    elapsed = time.time() - start

    assert elapsed < 0.5  # ~0.3 s overlapped, not 0.6 s back to back
    assert seen["embed_thread"] is not main
    # Both SQL queries stay on the caller's thread (Session isn't thread-safe).
    assert seen["keyword_thread"] is main and seen["semantic_thread"] is main
    np.testing.assert_array_equal(seen["embedding"], np.ones(3))
