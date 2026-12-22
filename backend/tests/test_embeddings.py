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
