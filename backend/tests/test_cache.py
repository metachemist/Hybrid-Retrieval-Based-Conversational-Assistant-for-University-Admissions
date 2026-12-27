"""Answer cache without Redis: hits, expiry, size limit and clearing."""
import pytest

from app.core import cache


@pytest.fixture(autouse=True)
def memory_only(monkeypatch):
    monkeypatch.setattr(cache, "_redis", None)
    monkeypatch.setattr(cache, "_disabled", True)
    cache.clear()
    yield
    cache.clear()


def test_round_trip_ignores_case_and_outer_spaces():
    cache.set_cached(cache.make_key("Fee kitni hai?", 10, True), {"response": "12,000"})
    assert cache.get_cached(cache.make_key("  fee KITNI hai? ", 10, True)) == {"response": "12,000"}
    assert cache.get_cached(cache.make_key("fee kitni hai?", 5, True)) is None


def test_expires(monkeypatch):
    cache.set_cached("k", {"a": 1}, ttl=10)
    later = cache.time.monotonic() + 11
    monkeypatch.setattr(cache.time, "monotonic", lambda: later)
    assert cache.get_cached("k") is None


def test_drops_least_recently_used(monkeypatch):
    monkeypatch.setattr(cache, "_MEMORY_SIZE", 2)
    cache.set_cached("a", {})
    cache.set_cached("b", {"n": 2})
    cache.get_cached("a")
    cache.set_cached("a", {"n": 1})
    cache.set_cached("c", {"n": 3})
    assert cache.get_cached("b") is None
    assert cache.get_cached("a") == {"n": 1}


def test_clear():
    cache.set_cached("k", {"a": 1})
    cache.clear()
    assert cache.get_cached("k") is None


def test_unreachable_redis_falls_back_to_memory(monkeypatch):
    monkeypatch.setattr(cache, "_disabled", False)
    monkeypatch.setattr(cache.settings, "REDIS_URL", "redis://127.0.0.1:1")
    cache.set_cached("k", {"a": 1})
    assert cache.get_cached("k") == {"a": 1}
