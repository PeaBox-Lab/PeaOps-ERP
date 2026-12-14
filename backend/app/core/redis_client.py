"""Shared Redis client factory (rate limiting + scheduler election).

Configured via ``PEAOPS_REDIS_URL`` (e.g. ``redis://redis:6379/0``). When
unset, callers keep the legacy single-process behaviour. The client is the
synchronous redis-py client with short socket timeouts: rate-limit checks
happen on a handful of abuse-prone endpoints and the scheduler lease runs
on a background thread, so brief blocking calls are acceptable and keep one
client implementation for both callers. Tests inject a fake by monkeypatching
:func:`_make_client`.
"""
from typing import Any

from app.core.config import settings

_client_cache: dict[str, Any] = {}


def redis_url() -> str:
    return (settings.redis_url or "").strip()


def _make_client(url: str):
    import redis as _redis

    return _redis.Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2, decode_responses=True)


def get_client(url: str | None = None):
    """Return a cached client for the configured URL, or None if unconfigured."""
    target = (url or redis_url()).strip()
    if not target:
        return None
    if target not in _client_cache:
        _client_cache[target] = _make_client(target)
    return _client_cache[target]
