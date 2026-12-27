"""
Response cache for chat answers.

Uses Redis when REDIS_URL is reachable, and process memory otherwise, so
repeated questions are instant either way. The in-memory store is per process
and lost on restart. The first connection error settles on memory for the life
of the process, so a down Redis does not add latency to every later request.

Call clear() whenever the documents change: a cached fee or deadline must not
outlive the source it was read from.
"""
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict

from .config import settings

logger = logging.getLogger(__name__)

_PREFIX = "chat:"

_redis = None
_disabled = False

# key -> (expiry on the monotonic clock, JSON), least recently used first.
# An answer with its citations is a few KB, so this tops out at a few MB.
_MEMORY_SIZE = 500
_memory: OrderedDict[str, tuple[float, str]] = OrderedDict()
_memory_lock = threading.Lock()


def _client():
    global _redis, _disabled
    if _disabled:
        return None
    if _redis is not None:
        return _redis
    if not settings.REDIS_URL:
        _disabled = True
        return None
    try:
        import redis

        client = redis.Redis.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=1,
            socket_timeout=1,
            decode_responses=True,
        )
        client.ping()
    except Exception as exc:  # noqa: BLE001 - any failure means "use memory"
        logger.warning("Redis unavailable, caching answers in memory: %s", exc)
        _disabled = True
        return None
    _redis = client
    return _redis


def make_key(query: str, top_k: int, use_hybrid: bool) -> str:
    raw = f"{query.strip().lower()}|{top_k}|{int(use_hybrid)}"
    return _PREFIX + hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _memory_get(key: str) -> str | None:
    with _memory_lock:
        entry = _memory.get(key)
        if entry is None:
            return None
        if entry[0] <= time.monotonic():
            del _memory[key]
            return None
        _memory.move_to_end(key)
        return entry[1]


def _memory_set(key: str, raw: str, ttl: int) -> None:
    with _memory_lock:
        _memory[key] = (time.monotonic() + ttl, raw)
        _memory.move_to_end(key)
        while len(_memory) > _MEMORY_SIZE:
            _memory.popitem(last=False)


def get_cached(key: str) -> dict | None:
    client = _client()
    try:
        raw = client.get(key) if client else _memory_get(key)
        return json.loads(raw) if raw else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cache read failed: %s", exc)
        return None


def set_cached(key: str, value: dict, ttl: int | None = None) -> None:
    client = _client()
    ttl = ttl or settings.CACHE_TTL_SECONDS
    try:
        raw = json.dumps(value)
        if client:
            client.set(key, raw, ex=ttl)
        else:
            _memory_set(key, raw, ttl)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cache write failed: %s", exc)


def clear() -> None:
    """Forget every cached answer."""
    with _memory_lock:
        _memory.clear()
    client = _client()
    if client is None:
        return
    try:
        keys = list(client.scan_iter(match=f"{_PREFIX}*", count=500))
        if keys:
            client.delete(*keys)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Cache clear failed: %s", exc)
