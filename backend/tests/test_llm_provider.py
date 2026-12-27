"""
Tests for LLM provider retry / failover policy (no network).
"""
import asyncio

import pytest

from app.services.rag import llm_provider as lp


class _ApiError(Exception):
    def __init__(self, code, message=""):
        super().__init__(message)
        self.code = code


def test_overloaded_503_not_retried_when_failover_exists():
    assert lp._is_retryable(_ApiError(503), retry_overloaded=False) is False
    assert lp._is_retryable(_ApiError(503), retry_overloaded=True) is True


def test_rate_limit_still_retried():
    assert lp._is_retryable(_ApiError(429), retry_overloaded=False) is True


def test_daily_quota_429_fails_over_at_once():
    # Shape of Gemini's error text when the free-tier daily quota is used up.
    exc = _ApiError(429, "RESOURCE_EXHAUSTED ... quotaId: "
                         "'GenerateRequestsPerDayPerProjectPerModel-FreeTier' ...")
    assert lp._is_retryable(exc) is False


def test_per_minute_429_still_retried():
    exc = _ApiError(429, "quotaId: 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier'")
    assert lp._is_retryable(exc) is True


def test_client_error_never_retried():
    assert lp._is_retryable(_ApiError(400)) is False


def test_only_last_available_provider_retries_overload(monkeypatch):
    monkeypatch.setattr(lp.settings, "GEMINI_API_KEY", "x")
    monkeypatch.setattr(lp.settings, "GEMINI_MODEL", "gemini-a")
    monkeypatch.setattr(lp.settings, "GEMINI_FALLBACK_MODEL", "gemini-b")
    monkeypatch.setattr(lp.settings, "OPENAI_API_KEY", "")
    primary, fallback = lp.LLMProvider().providers[:2]
    assert primary.retry_overloaded is False
    assert fallback.retry_overloaded is True


def test_thinking_config_per_model_family():
    assert lp.GeminiProvider(model="gemini-2.5-flash")._thinking_config().thinking_budget == 0
    assert lp.GeminiProvider(model="gemini-2.0-flash")._thinking_config() is None
    assert lp.GeminiProvider(model="gemini-3.6-flash")._thinking_config().thinking_level is not None


# --- deadlines -------------------------------------------------------------


class _FakeProvider(lp.LLMProviderBase):
    """Streams `chunks`, sleeping before each; records whether it was closed."""

    is_available = True
    name = ""

    def __init__(self, name, chunks):
        self.name = name
        self.chunks = chunks
        self.closed = False

    async def generate(self, *args):
        text = ""
        for delay, chunk in self.chunks:
            await asyncio.sleep(delay)
            text += chunk
        return text

    async def generate_stream(self, *args):
        try:
            for delay, chunk in self.chunks:
                await asyncio.sleep(delay)
                yield chunk
        finally:
            self.closed = True


@pytest.fixture
def chain(monkeypatch):
    monkeypatch.setattr(lp.settings, "LLM_FIRST_TEXT_TIMEOUT", 0.1)
    monkeypatch.setattr(lp.settings, "LLM_FIRST_TEXT_TIMEOUT_LAST", 0.4)
    monkeypatch.setattr(lp.settings, "LLM_ANSWER_TIMEOUT", 0.1)
    monkeypatch.setattr(lp.settings, "LLM_ANSWER_TIMEOUT_LAST", 0.4)
    monkeypatch.setattr(lp.settings, "LLM_STREAM_IDLE_TIMEOUT", 0.2)

    def build(*providers):
        llm = lp.LLMProvider()
        llm.providers = list(providers)
        llm._failure_counts = {p.name: 0 for p in providers}
        llm._last_failure_at = {p.name: 0.0 for p in providers}
        return llm

    return build


def _stream(llm):
    async def collect():
        return [item async for item in llm.stream_with_provider("q")]

    return asyncio.run(collect())


def test_stalled_model_hands_over_and_is_closed(chain):
    stalled = _FakeProvider("a", [(60, "never")])
    assert _stream(chain(stalled, _FakeProvider("b", [(0, "hi")]))) == [("hi", "b")]
    assert stalled.closed


def test_last_model_gets_longer(chain):
    slow = [(0.2, "hi")]
    assert _stream(chain(_FakeProvider("a", slow), _FakeProvider("b", slow))) == [("hi", "b")]
    assert _stream(chain(_FakeProvider("only", slow))) == [("hi", "only")]


def test_long_answer_is_not_cut_off_while_text_flows(chain):
    # Longer in total than the first-text limit, but never silent for long.
    chunks = [(0.05, "x")] * 8
    assert len(_stream(chain(_FakeProvider("a", chunks), _FakeProvider("b", [])))) == 8


def test_stall_mid_answer_raises_instead_of_splicing(chain):
    backup = _FakeProvider("b", [(0, "other")])
    with pytest.raises(TimeoutError):
        _stream(chain(_FakeProvider("a", [(0, "start"), (60, "end")]), backup))


def test_all_stalled_raises(chain):
    with pytest.raises(TimeoutError):
        _stream(chain(_FakeProvider("a", [(60, "")]), _FakeProvider("b", [(60, "")])))


def test_non_streaming_hands_over_too(chain):
    llm = chain(_FakeProvider("a", [(60, "never")]), _FakeProvider("b", [(0, "hi")]))
    assert asyncio.run(llm.generate_with_provider("q")) == ("hi", "b")


def test_stalled_model_is_tried_last_until_cooldown_ends(chain, monkeypatch):
    stalled = _FakeProvider("a", [(60, "never")])
    backup = _FakeProvider("b", [(0, "hi")])
    llm = chain(stalled, backup)
    _stream(llm)
    assert llm.get_current_provider() == "b"

    stalled.closed = False
    assert _stream(llm) == [("hi", "b")]
    assert not stalled.closed  # never started: the second user did not wait on it

    # Still used when the backup fails.
    stalled.chunks, backup.chunks = [(0, "back")], [(60, "")]
    assert _stream(llm) == [("back", "a")]

    # And first in line again once the cooldown is over.
    llm = chain(stalled, backup)
    llm._record_failure("a", TimeoutError())
    later = lp.time.monotonic() + llm._stall_cooldown + 1
    monkeypatch.setattr(lp.time, "monotonic", lambda: later)
    assert llm.get_current_provider() == "a"


def test_ordinary_error_does_not_demote(chain):
    llm = chain(_FakeProvider("a", []), _FakeProvider("b", []))
    llm._record_failure("a", _ApiError(500))
    assert llm.get_current_provider() == "a"
