"""
Tests for the query-embedding retry policy (no network).
"""
import numpy as np
import pytest

from app.services.retrieval import embeddings as emb


def _model_failing(times):
    model = emb.EmbeddingModel()
    calls = []

    def fake_embed(texts, task_type, batch_size=100, timeout_ms=None):
        calls.append(timeout_ms)
        if len(calls) <= times:
            raise TimeoutError("stalled")
        return np.ones((1, 3), dtype=np.float32)

    model._embed = fake_embed
    return model, calls


def test_query_embedding_retries_a_stalled_call():
    model, calls = _model_failing(times=1)
    assert model.encode_query("fee").shape == (3,)
    assert calls == [emb._QUERY_TIMEOUT_MS, emb._QUERY_TIMEOUT_MS]


def test_query_embedding_gives_up_after_max_attempts():
    model, calls = _model_failing(times=emb._QUERY_MAX_ATTEMPTS)
    with pytest.raises(TimeoutError):
        model.encode_query("fee")
    assert len(calls) == emb._QUERY_MAX_ATTEMPTS


def test_repeated_query_served_from_cache():
    model, calls = _model_failing(times=0)
    first = model.encode_query("fee kitni hai")
    second = model.encode_query("  fee   kitni hai ")  # whitespace-only difference
    assert len(calls) == 1
    np.testing.assert_array_equal(first, second)
    second[0] = 99  # callers get a copy; the cached vector is untouched
    assert model.encode_query("fee kitni hai")[0] == 1


def test_query_cache_evicts_least_recently_used(monkeypatch):
    monkeypatch.setattr(emb, "_QUERY_CACHE_SIZE", 2)
    model, calls = _model_failing(times=0)
    model.encode_query("a")
    model.encode_query("b")
    model.encode_query("a")  # refresh "a"
    model.encode_query("c")  # evicts "b"
    assert len(calls) == 3
    model.encode_query("a")
    assert len(calls) == 3
    model.encode_query("b")
    assert len(calls) == 4


def test_failed_query_embedding_is_not_cached():
    model, calls = _model_failing(times=emb._QUERY_MAX_ATTEMPTS)
    with pytest.raises(TimeoutError):
        model.encode_query("fee")
    assert model.encode_query("fee").shape == (3,)
