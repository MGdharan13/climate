import hashlib
import json
import os
import threading
from collections import OrderedDict

REDIS_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
REDIS_TTL_SECONDS = int(os.getenv("REDIS_TTL_SECONDS", "3600"))

_MEM_LOCK = threading.Lock()
_MEM_CACHE: OrderedDict[str, str] = OrderedDict()
_MEM_MAX_SIZE = 256

_REDIS_LOCK = threading.Lock()
_REDIS_CLIENT = None
_REDIS_CHECKED_AT = 0.0


def _get_redis():
    """Return a connected Redis client or None if Redis is unavailable."""
    global _REDIS_CLIENT, _REDIS_CHECKED_AT
    import time

    now = time.monotonic()
    with _REDIS_LOCK:
        if _REDIS_CLIENT is not None:
            try:
                _REDIS_CLIENT.ping()
                return _REDIS_CLIENT
            except Exception:
                _REDIS_CLIENT = None

        # Avoid retrying a dead Redis socket on every single call within 5 seconds
        if now - _REDIS_CHECKED_AT < 5.0:
            return None
        _REDIS_CHECKED_AT = now

        try:
            import redis

            client = redis.Redis.from_url(
                REDIS_URL,
                decode_responses=True,
                socket_connect_timeout=1.5,
                socket_timeout=1.5,
            )
            client.ping()
            _REDIS_CLIENT = client
            return _REDIS_CLIENT
        except Exception:
            _REDIS_CLIENT = None
            return None


def cache_backend() -> str:
    """Return 'redis' when Redis is reachable, otherwise 'memory'."""
    return "redis" if _get_redis() is not None else "memory"


def _qa_key(question: str, data_version: str) -> str:
    norm_q = " ".join((question or "").strip().lower().split())
    digest = hashlib.sha256(norm_q.encode("utf-8")).hexdigest()[:24]
    return f"climate:qa:{data_version}:{digest}"


def _gold_key(data_version: str) -> str:
    return f"climate:gold:{data_version}"


def cache_get_json(key: str) -> dict | None:
    """Get a JSON-decoded dict from Redis, falling back to in-memory cache."""
    client = _get_redis()
    if client is not None:
        try:
            raw = client.get(key)
            return json.loads(raw) if raw else None
        except Exception:
            pass

    with _MEM_LOCK:
        raw = _MEM_CACHE.get(key)
        if raw is None:
            return None
        _MEM_CACHE.move_to_end(key)
        return json.loads(raw)


def cache_set_json(key: str, value: dict, ttl: int = REDIS_TTL_SECONDS) -> str:
    """Store a JSON-encoded dict in Redis (with TTL) and in-memory cache; return backend name."""
    raw = json.dumps(value, default=str)
    with _MEM_LOCK:
        _MEM_CACHE[key] = raw
        _MEM_CACHE.move_to_end(key)
        while len(_MEM_CACHE) > _MEM_MAX_SIZE:
            _MEM_CACHE.popitem(last=False)

    client = _get_redis()
    if client is not None:
        try:
            client.setex(key, ttl, raw)
            return "redis"
        except Exception:
            pass
    return "memory"


def get_cached_answer(question: str, data_version: str) -> tuple[dict | None, str]:
    """Retrieve a cached Q&A response for (question, data_version) and return (payload, backend)."""
    key = _qa_key(question, data_version)
    backend = cache_backend()
    return cache_get_json(key), backend


def set_cached_answer(question: str, data_version: str, payload: dict) -> str:
    """Cache a Q&A response for (question, data_version) and return backend name."""
    return cache_set_json(_qa_key(question, data_version), payload)


def get_cached_gold(data_version: str) -> dict | None:
    """Retrieve cached Gold datasets for data_version."""
    return cache_get_json(_gold_key(data_version))


def set_cached_gold(data_version: str, datasets: dict) -> str:
    """Cache Gold datasets for data_version."""
    return cache_set_json(_gold_key(data_version), datasets)


def invalidate_all_caches() -> None:
    """Invalidate all cached Q&A and Gold keys in both Redis and in-memory fallback."""
    with _MEM_LOCK:
        _MEM_CACHE.clear()

    client = _get_redis()
    if client is not None:
        try:
            keys = list(client.scan_iter(match="climate:*", count=200))
            if keys:
                client.delete(*keys)
        except Exception:
            pass

