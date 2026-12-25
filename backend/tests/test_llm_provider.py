"""
Tests for LLM provider retry / failover policy (no network).
"""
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
