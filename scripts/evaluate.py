#!/usr/bin/env python3
"""
Evaluation Runner

Measures retrieval and generation quality against
data/test-queries/evaluation_dataset.csv.

For each query with ground-truth `relevant_documents`, computes Recall@5,
Recall@10 and MRR separately for keyword-only, semantic-only, and hybrid
retrieval (the comparison called for in docs/IMPLEMENTATION_PLAN.md Phase
4.5/8.2). For every query, also runs the full generation pipeline (same
steps as app/api/chat.py) and scores the answer for groundedness with an
LLM judge. The judge is a Gemini model - by default DEFAULT_JUDGE_MODEL,
chosen to differ from both generator models (GEMINI_MODEL and
GEMINI_FALLBACK_MODEL, either of which may serve a given answer) - set via
--judge-model (or the EVAL_JUDGE_MODEL env var). Any answer whose generator
model equals the judge is flagged `self_graded` and reported separately.
NOTE ON SELF-GRADING BIAS: generator and judge are still both Gemini (same
vendor, possibly shared training lineage), so groundedness scores are
likely optimistic; a human spot-check of a sample of responses should be done
before quoting them. Also scores citation validity (reported with its
denominator - answered queries that emitted at least one [N] marker -
alongside the no-answer rate) and response latency.

Judge and generation calls retry transient failures (429/5xx) with
exponential backoff, and a short sleep runs between queries, to stay
inside Gemini free-tier rate limits. The output JSON records the run
configuration (embedding model, generator model, judge model, date,
query counts) next to the summary and per-query results.

This is an automated proxy for the "Answer Correctness (human eval)"
target in the plan, not a replacement for it - a sample of responses
should still be spot-checked by a human before quoting these numbers in
the thesis.

Usage:
    python scripts/evaluate.py [--offset N] [--limit N] [--skip-generation]
                               [--judge-model MODEL] [--sleep SECONDS]
                               [--output path.json]
    python scripts/evaluate.py --merge PART.json [PART.json ...] [--output path.json]

Split runs (free-tier daily quota): run one batch per day, each written to
its own eval_results_part_<start>-<end>.json, then merge them:
    python scripts/evaluate.py --offset 0  --limit 20    # day 1: rows 1-20
    python scripts/evaluate.py --offset 20 --limit 21    # day 2: rows 21-41
    python scripts/evaluate.py --merge data/test-queries/eval_results_part_*.json

Keys: answers and embeddings use GEMINI_API_KEY (or EVAL_GEMINI_API_KEY if
set); the judge uses EVAL_JUDGE_GEMINI_API_KEY if set, so it can draw on a
separate project's quota.
"""
import argparse
import asyncio
import csv
import datetime
import json
import os
import random
import re
import statistics
import sys
import time

# Settings load `.env` relative to the current working directory; the real
# file lives in backend/. Load it explicitly so the script works when invoked
# from the repo root (the documented usage) as well as from backend/.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend'))
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), '..', 'backend', '.env'))

# Evaluation runs make ~3 Gemini calls per query and can use up a free-tier
# daily quota on their own. With EVAL_GEMINI_API_KEY set (a key from a
# separate Google Cloud project - quota is per project, not per key), every
# call this script makes, embeddings included, goes to that project instead
# of the live site's. Must run before app settings are imported: an
# environment variable takes precedence over backend/.env.
API_KEY_SOURCE = 'GEMINI_API_KEY'
if os.environ.get('EVAL_GEMINI_API_KEY'):
    os.environ['GEMINI_API_KEY'] = os.environ['EVAL_GEMINI_API_KEY']
    API_KEY_SOURCE = 'EVAL_GEMINI_API_KEY'

# The judge can use its own key (EVAL_JUDGE_GEMINI_API_KEY, from a different
# Google Cloud project) so judging and answer generation draw on separate
# free-tier quotas. Without it the judge shares the generation key.
JUDGE_API_KEY = os.environ.get('EVAL_JUDGE_GEMINI_API_KEY') or None
JUDGE_KEY_SOURCE = 'EVAL_JUDGE_GEMINI_API_KEY' if JUDGE_API_KEY else API_KEY_SOURCE

from app.core.database import SessionLocal
from app.models import Document
from app.core.config import settings
from app.services.roman_urdu import LanguageDetector, RomanUrduNormalizer
from app.services.retrieval.hybrid_retriever import HybridRetriever
from app.services.rag.llm_provider import get_llm_provider
from app.services.analytics.topic_classifier import classify as classify_topic
from app.api.chat import ChatRequest, _build_rag_context

import logging

# The evaluation runs dozens of queries in one process; SQLAlchemy's
# per-statement INFO logging floods the console (tens of thousands of lines)
# during that. Setting the logger level is not enough: with create_engine
# (echo=True) the engine logs through InstanceLogger, which calls _log()
# directly and bypasses isEnabledFor(). A logger filter is consulted in
# Logger.handle() regardless, so drop everything below WARNING there.
class _QuietSqlFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= logging.WARNING


for _name in ("sqlalchemy", "sqlalchemy.engine", "sqlalchemy.engine.Engine"):
    _sql_logger = logging.getLogger(_name)
    _sql_logger.setLevel(logging.WARNING)
    _sql_logger.addFilter(_QuietSqlFilter())

DATASET_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'data', 'test-queries', 'evaluation_dataset.csv'
)
DEFAULT_OUTPUT = os.path.join(
    os.path.dirname(__file__), '..', 'data', 'test-queries', 'eval_results.json'
)

NO_ANSWER_MARKERS = [
    "i don't have enough information",
    "i couldn't find relevant information",
]

JUDGE_SYSTEM = """You are evaluating a RAG chatbot's answer for factual groundedness.
Given the SOURCE CONTEXT the chatbot was given, and its RESPONSE, rate whether every
factual claim in the response is actually supported by the source context.

Respond with ONLY a JSON object, no other text:
{"verdict": "grounded" | "partially_grounded" | "not_grounded", "reason": "<one sentence>"}

- "grounded": every factual claim is directly supported by the context, no invented facts
- "partially_grounded": most claims supported, but some detail is unsupported or invented
- "not_grounded": response makes claims not supported by the context, or contradicts it
"""

language_detector = LanguageDetector()
normalizer = RomanUrduNormalizer(use_translation=False)


def load_dataset(path):
    rows = []
    with open(path, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get('query') is None:
                continue
            rows.append({
                'query': row.get('query', ''),
                'expected_language': (row.get('expected_language') or '').strip(),
                'expected_topic': (row.get('expected_topic') or '').strip(),
                'relevant_documents': [
                    d.strip() for d in (row.get('relevant_documents') or '').split(';') if d.strip()
                ],
                'notes': row.get('notes', ''),
            })
    return rows


def is_no_answer(text: str) -> bool:
    lower = text.lower()
    return any(marker in lower for marker in NO_ANSWER_MARKERS)


def chunk_titles(results, db):
    titles = []
    for item in results:
        chunk = item[0]
        doc = db.query(Document).filter_by(id=chunk.doc_id).first()
        titles.append(doc.title if doc else None)
    return titles


def compute_recall_mrr(retrieved_titles, relevant_docs):
    if not relevant_docs:
        return None
    relevant_set = set(relevant_docs)
    top5 = retrieved_titles[:5]
    top10 = retrieved_titles[:10]
    mrr = 0.0
    for i, t in enumerate(retrieved_titles):
        if t in relevant_set:
            mrr = 1.0 / (i + 1)
            break
    return {
        'recall@5': 1.0 if any(t in relevant_set for t in top5) else 0.0,
        'recall@10': 1.0 if any(t in relevant_set for t in top10) else 0.0,
        'mrr': mrr,
    }


def evaluate_retrieval(retriever, query, db, relevant_docs, top_k=25):
    # Score retrieval on the query the app actually retrieves with: Roman Urdu
    # and code-mixed queries are spelling-normalized first (app/api/chat.py).
    lang, _ = language_detector.detect(query)
    if lang in ('ur', 'mixed'):
        query = normalizer.normalize(query)
    kw = retriever._keyword_search(query, db, top_k=top_k)
    sem = retriever._semantic_search(query, db, top_k=top_k)
    hybrid = retriever.retrieve(query=query, db=db, top_k=top_k, use_hybrid=True)

    return {
        'keyword': compute_recall_mrr(chunk_titles(kw, db), relevant_docs),
        'semantic': compute_recall_mrr(chunk_titles(sem, db), relevant_docs),
        'hybrid': compute_recall_mrr(chunk_titles(hybrid, db), relevant_docs),
    }


async def run_generation(query, db, retriever, llm_provider):
    """Answer `query` exactly the way the app does, and time it.

    Retrieval and prompt building go through the app's own
    _build_rag_context (app/api/chat.py) rather than a copy of it. The copy
    that used to live here had drifted: it retrieved 25 chunks where the app
    uses 10, looked up each chunk's document in its own Neon round trip
    (~2.9 s of a 7 s "latency"), dropped the answer-in-the-query's-language
    instruction, skipped the aggregation path, and recorded the provider next
    in line rather than the one that answered.
    """
    start = time.time()
    ctx = _build_rag_context(query, db, ChatRequest(query=query))
    lang = ctx.language if ctx else language_detector.detect(query)[0]
    normalized = ctx.normalized_query if ctx else (
        normalizer.normalize(query) if lang in ('ur', 'mixed') else query
    )
    if ctx is None:
        return {
            'response': "I couldn't find relevant information about this in the admission documents.",
            'citations': [],
            'cited_documents': [],
            'has_citation_markers': False,
            'citation_markers_valid': None,
            'latency_ms': int((time.time() - start) * 1000),
            'retrieval_ms': int((time.time() - start) * 1000),
            'language': lang,
            'provider': 'none',
            'topic_predicted': classify_topic(normalized),
            'context_for_judge': '',
        }
    retrieval_ms = int((time.time() - start) * 1000)
    citations = ctx.citations

    try:
        response_text, provider_name = await llm_provider.generate_with_provider(
            prompt=ctx.user_prompt,
            system_prompt=ctx.system_prompt,
            temperature=settings.LLM_TEMPERATURE,
            max_tokens=ctx.max_tokens,
        )
    except Exception as e:
        response_text = f"[ERROR: {e}]"
        provider_name = 'error'

    latency_ms = int((time.time() - start) * 1000)

    marker_indices = re.findall(r'\[(\d+)\]', response_text)
    citation_markers_valid = (
        all(1 <= int(m) <= len(citations) for m in marker_indices) if marker_indices else None
    )
    cited_documents = set()
    for m in marker_indices:
        idx = int(m) - 1
        if 0 <= idx < len(citations):
            cited_documents.add(citations[idx].document_title)

    # The judge sees the chunks the prompt actually carried, not a fixed 10.
    prompt_chunks = ctx.chunks[:len(citations)] if citations else ctx.chunks[:10]
    return {
        'response': response_text,
        'citations': [c.format() for c in citations],
        'cited_documents': sorted(cited_documents),
        'has_citation_markers': len(marker_indices) > 0,
        'citation_markers_valid': citation_markers_valid,
        'latency_ms': latency_ms,
        'retrieval_ms': retrieval_ms,
        'language': lang,
        'provider': provider_name,
        'topic_predicted': classify_topic(normalized),
        'context_for_judge': "\n\n".join(f"[{i + 1}] {c.content}" for i, c in enumerate(prompt_chunks)),
    }


# Retry policy for judge calls under Gemini free-tier rate limits (429/5xx).
JUDGE_MAX_ATTEMPTS = 5
# Default judge: a Gemini checkpoint that is neither generator model. The
# judge used to default to GEMINI_FALLBACK_MODEL, which also generates
# whenever the primary is overloaded - and then graded its own answers.
DEFAULT_JUDGE_MODEL = 'gemini-2.5-flash-lite'
JUDGE_BASE_DELAY = 2.0   # seconds; doubles per attempt
JUDGE_MAX_DELAY = 30.0
# Short pause between queries so generation + judge stay under the free-tier
# per-minute request budget (2 calls per query plus embeddings).
DEFAULT_SLEEP_BETWEEN_QUERIES = 1.5

# Statuses worth retrying: rate limits and transient server errors.
_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def _retryable_status(exc: Exception) -> bool:
    """True for a rate-limit / transient-server / transport failure."""
    code = getattr(exc, 'code', None)
    if isinstance(code, int):
        return code in _RETRYABLE_STATUS
    resp = getattr(exc, 'response', None)
    code = getattr(resp, 'status_code', None)
    if isinstance(code, int):
        return code in _RETRYABLE_STATUS
    return isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError))


class GeminiJudge:
    """Gemini-backed judge client (different checkpoint than the generator).

    Uses the google-genai async API with exponential backoff on transient
    failures so a free-tier 429 does not abort the whole run.
    """

    def __init__(self, model: str):
        api_key = JUDGE_API_KEY or settings.GEMINI_API_KEY
        if not api_key:
            raise RuntimeError("EVAL_JUDGE_GEMINI_API_KEY or GEMINI_API_KEY is required for the LLM judge")
        if model in generator_models():
            print(
                f"WARNING: judge model {model!r} is also a generator model; "
                "answers it served will be self-graded (flagged and reported "
                "separately)."
            )
        from google import genai
        from google.genai import types
        self.model = model
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=60_000),
        )
        self._types = types
        # Thinking config is model-family specific: 2.5-series takes
        # thinking_budget, 3.x takes thinking_level (the wrong one is a 400).
        # A judge verdict is one short JSON object, so thinking is wasted
        # tokens - and on 2.5-series default thinking would silently eat the
        # output budget and truncate the JSON mid-string.
        if model.startswith('gemini-2.5'):
            self._thinking_config = types.ThinkingConfig(thinking_budget=0)
        elif model.startswith('gemini-3.'):
            self._thinking_config = types.ThinkingConfig(thinking_level='low')
        else:
            self._thinking_config = None

    def _build_config(self, system_prompt: str):
        kwargs = {
            'system_instruction': system_prompt,
            'temperature': 0.0,
            # Headroom so remaining thinking tokens (if any) can never
            # truncate the verdict JSON.
            'max_output_tokens': 1024,
        }
        if self._thinking_config is not None:
            kwargs['thinking_config'] = self._thinking_config
        return self._types.GenerateContentConfig(**kwargs)

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        config = self._build_config(system_prompt)
        last_error = None
        for attempt in range(JUDGE_MAX_ATTEMPTS):
            try:
                response = await self._client.aio.models.generate_content(
                    model=self.model, contents=user_prompt, config=config,
                )
                try:
                    text = response.text
                except Exception:  # SDK raises when the only candidate was blocked
                    text = None
                if text and text.strip():
                    return text
                last_error = RuntimeError("empty judge response")
            except Exception as e:
                # Model rejected our thinking config (e.g. a checkpoint that
                # supports neither budget nor level): drop it and retry.
                if self._thinking_config is not None and 'thinking' in str(e).lower():
                    print(f"    judge {self.model}: thinking config rejected ({e}); "
                          "retrying without it")
                    self._thinking_config = None
                    config = self._build_config(system_prompt)
                    continue
                if not _retryable_status(e) or attempt + 1 >= JUDGE_MAX_ATTEMPTS:
                    raise
                last_error = e
                delay = min(JUDGE_MAX_DELAY, JUDGE_BASE_DELAY * (2 ** attempt))
                print(f"    judge {self.model} attempt {attempt + 1}/{JUDGE_MAX_ATTEMPTS} "
                      f"failed ({e}); retrying in {delay:.1f}s")
                await asyncio.sleep(delay + random.uniform(0, 1.0))
                continue
            # Empty-but-successful response: also worth a bounded retry.
            delay = min(JUDGE_MAX_DELAY, JUDGE_BASE_DELAY * (2 ** attempt))
            print(f"    judge {self.model} attempt {attempt + 1}/{JUDGE_MAX_ATTEMPTS} "
                  f"returned empty; retrying in {delay:.1f}s")
            await asyncio.sleep(delay + random.uniform(0, 1.0))
        raise last_error or RuntimeError("judge failed")


def generator_models() -> dict:
    """LLMProvider provider name -> the model id it generates with."""
    models = {'gemini': settings.GEMINI_MODEL}
    if settings.GEMINI_FALLBACK_MODEL:
        models['gemini-fallback'] = settings.GEMINI_FALLBACK_MODEL
    if settings.OPENAI_API_KEY:
        models['openai'] = settings.OPENAI_MODEL
    return models


def make_judge_client(model: str = None) -> GeminiJudge:
    """Build the judge client. Model: --judge-model, then the
    EVAL_JUDGE_MODEL env var, then DEFAULT_JUDGE_MODEL."""
    judge_model = model or os.environ.get('EVAL_JUDGE_MODEL') or DEFAULT_JUDGE_MODEL
    return GeminiJudge(judge_model)


async def judge_response(judge_client, query, response_text, context):
    if is_no_answer(response_text) or not context.strip():
        return {'verdict': 'no_answer_given', 'reason': 'declined to answer or no context'}
    if response_text.startswith('[ERROR:'):
        return {'verdict': 'error', 'reason': response_text}

    user_prompt = f"SOURCE CONTEXT:\n{context}\n\nQUERY: {query}\n\nRESPONSE: {response_text}"
    try:
        raw = await judge_client.complete(JUDGE_SYSTEM, user_prompt)
        match = re.search(r'\{.*\}', raw, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                pass
        return {'verdict': 'unparseable', 'reason': raw[:200]}
    except Exception as e:
        return {'verdict': 'error', 'reason': str(e)}


def percentile(values, pct):
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, int(len(s) * pct))
    return s[idx]


def _judged(verdict) -> bool:
    """True if the judge actually scored this response. A judge failure
    (quota, outage) says nothing about the answer, so it must not count
    as "not grounded" - it once turned a 429 quota cap into a 46% score."""
    return bool(verdict) and verdict != 'error'


def summarize(per_query):
    retrieval_rows = [r for r in per_query if r.get('retrieval')]
    summary = {'retrieval': {}, 'generation': {}, 'by_language': {}}

    for mode in ('keyword', 'semantic', 'hybrid'):
        vals = [r['retrieval'][mode] for r in retrieval_rows if r['retrieval'].get(mode)]
        if vals:
            summary['retrieval'][mode] = {
                'recall@5': statistics.mean(v['recall@5'] for v in vals),
                'recall@10': statistics.mean(v['recall@10'] for v in vals),
                'mrr': statistics.mean(v['mrr'] for v in vals),
                'n': len(vals),
            }

    gen_rows = [r for r in per_query if r.get('generation')]
    if gen_rows:
        no_answer_count = sum(
            1 for r in gen_rows if is_no_answer(r['generation']['response'])
        )
        no_answer_rate = no_answer_count / len(gen_rows)
        # Citation validity denominator: answered queries only (responses that
        # are not the canned no-answer refusal). Among those, only responses
        # that actually emitted >=1 [N] marker have a True/False validity flag;
        # answered responses with zero markers are counted separately.
        answered_rows = [
            r for r in gen_rows
            if not is_no_answer(r['generation']['response'])
            and not r['generation']['response'].startswith('[ERROR:')
            and not r['generation']['response'].startswith('[skipped')
        ]
        answered_with_marker = [
            r for r in answered_rows
            if r['generation'].get('citation_markers_valid') is not None
        ]
        citation_valid_rate = (
            statistics.mean(
                1.0 if r['generation']['citation_markers_valid'] else 0.0
                for r in answered_with_marker
            ) if answered_with_marker else None
        )
        latencies = [r['generation']['latency_ms'] for r in gen_rows]
        verdicts = [r.get('judge', {}).get('verdict') for r in gen_rows]
        # Groundedness denominator: all generated responses (no-answer refusals
        # count as not grounded, since the user got no usable answer).
        # None, not a crash, when nothing in the group was judged - e.g. every
        # judge call for one language hit the daily quota.
        def _grounded(rows):
            vs = [r.get('judge', {}).get('verdict') for r in rows]
            vs = [v for v in vs if _judged(v)]
            return statistics.mean(
                1.0 if v in ('grounded', 'partially_grounded') else 0.0 for v in vs
            ) if vs else None

        grounded_rate = _grounded(gen_rows)

        # Which model answered matters twice over: the primary and fallback
        # differ in latency, and any answer from the judge's own model is
        # self-graded. Break both out rather than hide them in one average.
        by_provider = {}
        for name in sorted({r['generation'].get('provider') or 'none' for r in gen_rows}):
            rows = [r for r in gen_rows if (r['generation'].get('provider') or 'none') == name]
            lat = sorted(r['generation']['latency_ms'] for r in rows)
            by_provider[name] = {
                'model': rows[0]['generation'].get('generator_model'),
                'n': len(rows),
                'grounded_or_partial_rate': _grounded(rows),
                'median_latency_ms': statistics.median(lat),
                'max_latency_ms': lat[-1],
            }
        independent_rows = [r for r in gen_rows if not r.get('judge', {}).get('self_graded')]

        topic_matches = [
            1.0 if r['expected_topic'] and r['generation']['topic_predicted'] == r['expected_topic'] else 0.0
            for r in gen_rows if r['expected_topic']
        ]

        summary['generation'] = {
            'n': len(gen_rows),
            'answered_n': len(answered_rows),
            'no_answer_count': no_answer_count,
            'no_answer_rate': no_answer_rate,
            'citation_valid_rate': citation_valid_rate,
            'citation_denominator_n': len(answered_with_marker),
            'citation_denominator': 'answered queries with >=1 citation marker',
            'grounded_or_partial_rate': grounded_rate,
            'grounded_denominator_n': sum(1 for v in verdicts if _judged(v)),
            'judge_error_n': sum(1 for v in verdicts if v == 'error'),
            'grounded_denominator': 'responses the judge scored (no-answer counts as not grounded; judge errors excluded)',
            'avg_latency_ms': statistics.mean(latencies),
            'p95_latency_ms': percentile(latencies, 0.95),
            'topic_classification_accuracy': statistics.mean(topic_matches) if topic_matches else None,
            'self_graded_n': len(gen_rows) - len(independent_rows),
            'grounded_or_partial_rate_independent': _grounded(independent_rows),
            'by_provider': by_provider,
        }

        for lang in ('en', 'ur', 'mixed'):
            lang_rows = [r for r in gen_rows if r['expected_language'] == lang]
            if not lang_rows:
                continue
            lang_verdicts = [r.get('judge', {}).get('verdict') for r in lang_rows]
            success_rate = _grounded(lang_rows)
            summary['by_language'][lang] = {
                'n': len(lang_rows),
                'judged_n': sum(1 for v in lang_verdicts if _judged(v)),
                'success_rate': success_rate,
                'avg_latency_ms': statistics.mean(r['generation']['latency_ms'] for r in lang_rows),
            }

    return summary


def print_summary(summary):
    print("\n" + "=" * 60)
    print("RETRIEVAL METRICS (averaged over queries with ground truth)")
    print("=" * 60)
    for mode, m in summary['retrieval'].items():
        print(f"  {mode:10s}  Recall@5={m['recall@5']:.1%}  Recall@10={m['recall@10']:.1%}  "
              f"MRR={m['mrr']:.3f}  (n={m['n']})")

    g = summary.get('generation') or {}
    if g:
        print("\n" + "=" * 60)
        print("GENERATION METRICS")
        print("=" * 60)
        print(f"  Responses generated:         {g['n']}")
        print(f"  Answered (non-refusal):      {g['answered_n']}")
        print(f"  No-answer rate:              {g['no_answer_rate']:.1%}  "
              f"({g['no_answer_count']}/{g['n']})")
        if g['citation_valid_rate'] is not None:
            print(f"  Citation marker validity:     {g['citation_valid_rate']:.1%}  "
                  f"(denominator: {g['citation_denominator_n']} {g['citation_denominator']})")
        if g['grounded_or_partial_rate'] is not None:
            print(f"  Grounded/partial (LLM judge): {g['grounded_or_partial_rate']:.1%}  "
                  f"(denominator: {g['grounded_denominator_n']} {g['grounded_denominator']})")
            print("    <- proxy for Answer Correctness, verify with human sample")
        if g.get('judge_error_n'):
            print(f"  Judge errors (excluded):      {g['judge_error_n']}  <- rerun when judge quota resets")
        if g.get('self_graded_n'):
            ind = g['grounded_or_partial_rate_independent']
            print(f"  Self-graded responses:        {g['self_graded_n']}  (judge == generator); "
                  f"grounded excluding them: {ind:.1%}" if ind is not None else "")
        for name, p in (g.get('by_provider') or {}).items():
            gr = f"{p['grounded_or_partial_rate']:.1%}" if p['grounded_or_partial_rate'] is not None else "n/a"
            print(f"    {name:16s} {str(p['model']):22s} n={p['n']:<3d} grounded={gr}  "
                  f"median={p['median_latency_ms'] / 1000:.1f}s  max={p['max_latency_ms'] / 1000:.1f}s")
        print(f"  Avg latency:                  {g['avg_latency_ms'] / 1000:.2f}s")
        print(f"  P95 latency:                  {g['p95_latency_ms'] / 1000:.2f}s")
        if g['topic_classification_accuracy'] is not None:
            print(f"  Topic classification accuracy:{g['topic_classification_accuracy']:.1%}")

        print("\n" + "=" * 60)
        print("BY LANGUAGE")
        print("=" * 60)
        for lang, stats in summary['by_language'].items():
            sr = f"{stats['success_rate']:.1%}" if stats['success_rate'] is not None else "n/a"
            print(f"  {lang:6s}  success_rate={sr}  avg_latency={stats['avg_latency_ms'] / 1000:.2f}s  (n={stats['n']}, judged={stats.get('judged_n', stats['n'])})")

    print("\n" + "=" * 60)
    print("VS. THESIS SUCCESS CRITERIA (docs/IMPLEMENTATION_PLAN.md)")
    print("=" * 60)
    hybrid = summary['retrieval'].get('hybrid', {})
    if hybrid:
        r5 = hybrid['recall@5']
        print(f"  Retrieval Recall@5 > 80%:     {r5:.1%}  {'PASS' if r5 > 0.8 else 'FAIL'}")
    if g.get('citation_valid_rate') is not None:
        cv = g['citation_valid_rate']
        print(f"  Citation Accuracy > 90%:      {cv:.1%}  {'PASS' if cv > 0.9 else 'FAIL'}")
    if g:
        avg_s = g['avg_latency_ms'] / 1000
        print(f"  Avg Response Time < 3s:       {avg_s:.2f}s  {'PASS' if avg_s < 3 else 'FAIL'}")
    ur = summary['by_language'].get('ur')
    mixed = summary['by_language'].get('mixed')
    ur_rows = [x for x in (ur, mixed) if x and x['success_rate'] is not None]
    if ur_rows:
        ur_success = statistics.mean(x['success_rate'] for x in ur_rows)
        print(f"  Roman Urdu Success > 70%:     {ur_success:.1%}  {'PASS' if ur_success > 0.7 else 'FAIL'}")


def merge_parts(paths, output):
    """Combine part files from batched runs (--offset/--limit) into one
    report. No API calls: the summary is recomputed from the saved rows.

    If two parts contain the same dataset row (e.g. a batch was rerun after
    a quota failure), the part listed later wins.
    """
    rows, configs = {}, []
    for path in paths:
        with open(path, encoding='utf-8') as f:
            part = json.load(f)
        configs.append(part['config'])
        for r in part['per_query']:
            if 'dataset_index' not in r:
                raise SystemExit(f"{path}: rows have no dataset_index (made before --offset existed); rerun that batch")
            rows[r['dataset_index']] = r

    per_query = [rows[i] for i in sorted(rows)]
    total = configs[0]['dataset_rows_total']
    missing = sorted(set(range(total)) - set(rows))
    # Differing models or dataset sizes would make the merged numbers
    # meaningless, so refuse rather than average them together.
    for key in ('dataset_rows_total', 'embedding_model', 'generator_model', 'judge_model'):
        values = {c.get(key) for c in configs}
        if len(values) > 1:
            raise SystemExit(f"Parts disagree on {key}: {sorted(map(str, values))}; not merging")

    config = dict(configs[0])
    config.update({
        'date': sorted({c['date'] for c in configs}),
        'dataset_rows': [1, total],
        'queries_run': len(per_query),
        'retrieval_scored_queries': sum(1 for r in per_query if r['relevant_documents']),
        'generation_scored_queries': sum(1 for r in per_query if 'judge' in r),
        'api_key_source': sorted({c.get('api_key_source') for c in configs}, key=str),
        'judge_api_key_source': sorted({c.get('judge_api_key_source') for c in configs}, key=str),
        'merged_from': [os.path.basename(p) for p in paths],
        'missing_dataset_rows': [i + 1 for i in missing],
    })
    summary = summarize(per_query)
    with open(output, 'w', encoding='utf-8') as f:
        json.dump({'config': config, 'summary': summary, 'per_query': per_query}, f, indent=2, ensure_ascii=False)
    print_summary(summary)
    if missing:
        print(f"\nWARNING: dataset rows not in any part: {[i + 1 for i in missing]}")
    print(f"\nMerged {len(paths)} part(s), {len(per_query)} queries -> {output}")


async def main():
    parser = argparse.ArgumentParser(description="Evaluate retrieval + generation quality")
    parser.add_argument('--limit', type=int, default=None, help="Only run N queries (from --offset)")
    parser.add_argument(
        '--offset', type=int, default=0,
        help="Skip the first N dataset rows; with --limit, runs a batch (e.g. "
             "--offset 20 --limit 20 for the second day of a split run)"
    )
    parser.add_argument('--skip-generation', action='store_true', help="Retrieval metrics only (fast, no LLM calls)")
    parser.add_argument(
        '--output', default=None,
        help=f"Path to write detailed JSON results (default: {os.path.relpath(DEFAULT_OUTPUT)}, "
             "or eval_results_part_<start>-<end>.json next to it for a partial batch)"
    )
    parser.add_argument(
        '--merge', nargs='+', metavar='PART_JSON', default=None,
        help="Combine part files from batched runs into one report (no API "
             "calls); writes --output, default the full results file"
    )
    parser.add_argument(
        '--judge-model', default=None,
        help="Gemini model for the groundedness judge (default: EVAL_JUDGE_MODEL "
             f"env var, then {DEFAULT_JUDGE_MODEL}; should differ from both "
             "GEMINI_MODEL and GEMINI_FALLBACK_MODEL)"
    )
    parser.add_argument(
        '--sleep', type=float, default=DEFAULT_SLEEP_BETWEEN_QUERIES,
        help="Seconds to sleep between queries (free-tier rate-limit pacing)"
    )
    args = parser.parse_args()

    if args.merge:
        merge_parts(args.merge, args.output or DEFAULT_OUTPUT)
        return

    dataset = load_dataset(DATASET_PATH)
    total_dataset_rows = len(dataset)
    if args.offset < 0 or args.offset >= total_dataset_rows:
        parser.error(f"--offset must be between 0 and {total_dataset_rows - 1}")
    start = args.offset
    end = min(start + args.limit, total_dataset_rows) if args.limit else total_dataset_rows
    dataset = dataset[start:end]
    is_partial = (start, end) != (0, total_dataset_rows)
    if args.output is None:
        args.output = (
            os.path.join(os.path.dirname(DEFAULT_OUTPUT), f'eval_results_part_{start + 1:02d}-{end:02d}.json')
            if is_partial else DEFAULT_OUTPUT
        )

    db = SessionLocal()
    retriever = HybridRetriever()
    llm_provider = get_llm_provider() if not args.skip_generation else None
    judge = make_judge_client(args.judge_model) if not args.skip_generation else None
    judge_model = judge.model if judge is not None else None

    config = {
        'date': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d'),
        'embedding_model': settings.EMBEDDING_MODEL,
        'embedding_dimension': settings.EMBEDDING_DIMENSION,
        'generator_model': settings.GEMINI_MODEL,
        'judge_model': judge_model,
        'api_key_source': API_KEY_SOURCE,
        'judge_api_key_source': JUDGE_KEY_SOURCE if not args.skip_generation else None,
        'dataset_rows': [start + 1, end],
        'dataset': os.path.relpath(DATASET_PATH, os.path.join(os.path.dirname(__file__), '..')),
        'dataset_rows_total': total_dataset_rows,
        'queries_run': len(dataset),
        'retrieval_scored_queries': sum(1 for r in dataset if r['relevant_documents']),
        'generation_scored_queries': 0 if args.skip_generation else len(dataset),
        'skip_generation': bool(args.skip_generation),
        'sleep_between_queries_s': args.sleep,
    }
    print(f"Config: {json.dumps(config, indent=2)}")

    per_query = []
    for i, row in enumerate(dataset):
        query = row['query'].strip()
        print(f"[{i + 1}/{len(dataset)}] (row {start + i + 1}) {query!r}")

        result = {
            'dataset_index': start + i,
            'query': query,
            'expected_language': row['expected_language'],
            'expected_topic': row['expected_topic'],
            'relevant_documents': row['relevant_documents'],
            'notes': row['notes'],
        }

        if not query:
            # Empty-query edge case: exercise the pipeline's guard behavior only.
            result['generation'] = {'response': '[skipped: empty query]', 'latency_ms': 0}
            per_query.append(result)
            continue

        if row['relevant_documents']:
            result['retrieval'] = evaluate_retrieval(retriever, query, db, row['relevant_documents'])

        if not args.skip_generation:
            gen = await run_generation(query, db, retriever, llm_provider)
            result['generation'] = gen
            result['judge'] = await judge_response(judge, query, gen['response'], gen['context_for_judge'])
            gen['generator_model'] = generator_models().get(gen.get('provider'))
            result['judge']['self_graded'] = gen['generator_model'] == judge_model
            if args.sleep > 0 and i < len(dataset) - 1:
                await asyncio.sleep(args.sleep)

        per_query.append(result)

    db.close()

    # Save the raw per-query results first: a full run is ~10 minutes of
    # rate-limited API calls, and a bug in summarizing once threw all of it away.
    def write(summary):
        with open(args.output, 'w', encoding='utf-8') as f:
            json.dump(
                {'config': config, 'summary': summary, 'per_query': per_query},
                f, indent=2, ensure_ascii=False
            )

    write(None)
    summary = summarize(per_query)
    write(summary)
    print_summary(summary)
    print(f"\nDetailed results written to {args.output}")


if __name__ == '__main__':
    asyncio.run(main())
