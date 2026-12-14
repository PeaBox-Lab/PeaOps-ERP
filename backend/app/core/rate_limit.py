"""Sliding-window rate limiting for credential and abuse-prone endpoints.

Limits are per (rule, client IP, authenticated account when a valid bearer
token is present), so one NATed office does not lock every user out of
account-scoped endpoints, while unauthenticated credential endpoints stay
IP-scoped. ``X-Forwarded-For`` is honoured only when
``PEAOPS_TRUST_PROXY_HEADERS`` is enabled (the production proxy sets it;
direct deployments must not trust client-supplied headers).

Backends
--------
* **Redis (shared)** when ``PEAOPS_REDIS_URL`` is set: an atomic Lua
  sliding-window (sorted-set) check, so limits hold across all
  workers/replicas.
* **In-process**: the legacy per-process limiter. Used when no Redis URL is
  configured, and as a *degraded fallback* if Redis is unreachable at
  request time (availability beats exactness during a Redis outage; the
  per-process counts are a subset of the true counts, never looser than
  single-process semantics).

The rule set below is the contract both backends preserve.
"""
import time
import uuid
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core import redis_client
from app.core.config import settings
from app.security.rules import decode_access_token

# Atomic sliding window: prune out-of-window entries, count, add if under limit.
_REDIS_ALLOW_SCRIPT = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local now = tonumber(ARGV[2])
local window = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
if redis.call('ZCARD', key) >= limit then return 0 end
redis.call('ZADD', key, now, ARGV[4])
redis.call('EXPIRE', key, window + 5)
return 1
"""

_WINDOW = 60
_BUCKETS_MAX = 4096
_buckets: dict[str, deque] = defaultdict(deque)

# Exact-path limits (legacy names kept for the login/refresh rules).
_LIMITS = {"/api/v1/auth/login": 10, "/api/v1/auth/refresh": 20}

# (rule id, method, match kind, pattern, limit per window)
_RULES = [
    ("mfa-verify", "POST", "exact", "/api/v1/auth/mfa/verify", 10),
    ("mfa-reset", "POST", "exact", "/api/v1/auth/mfa/reset", 5),
    ("mfa-setup", "GET", "exact", "/api/v1/auth/mfa/setup", 5),
    ("change-password", "POST", "exact", "/api/v1/auth/change-password", 5),
    ("switch-company", "POST", "exact", "/api/v1/auth/switch-company", 10),
    ("sso-callback", "GET", "exact", "/api/v1/auth/sso/callback", 20),
    ("bulk-import", "POST", "exact", "/api/v1/admin/bulk-import", 5),
    ("dsr-delete", "POST", "exact", "/api/v1/dsr/delete", 5),
    ("send-email", "POST", "suffix", "/send-email", 20),
    ("peawork-operate", "POST", "prefix", "/api/v1/integrations/peawork/", 30),
    ("export", "GET", "contains", "/export", 60),
]


def _rule_for(method: str, path: str):
    if path in _LIMITS:
        return path, _LIMITS[path]
    for rule_id, rule_method, kind, pattern, limit in _RULES:
        if method != rule_method:
            continue
        if kind == "exact" and path == pattern:
            return rule_id, limit
        if kind == "prefix" and path.startswith(pattern):
            return rule_id, limit
        if kind == "suffix" and path.endswith(pattern):
            return rule_id, limit
        if kind == "contains" and pattern in path:
            return rule_id, limit
    return None


def _client_ip(request: Request) -> str:
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip() or "unknown"
    return request.client.host if request.client else "unknown"


def _account_key(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        try:
            return str(decode_access_token(header[7:], settings.secret_key).get("sub", ""))
        except Exception:
            return ""
    return ""


def _prune(now: float) -> None:
    for key in list(_buckets):
        bucket = _buckets[key]
        while bucket and now - bucket[0] > _WINDOW:
            bucket.popleft()
        if not bucket:
            del _buckets[key]


def _redis_allow(key: str, limit: int, now: float):
    """True/False from Redis, or None when Redis is unconfigured/unreachable."""
    client = redis_client.get_client()
    if client is None:
        return None
    try:
        result = client.eval(
            _REDIS_ALLOW_SCRIPT, 1, f"peaops:rl:{key}", limit, now, _WINDOW,
            f"{now}:{uuid.uuid4().hex}",
        )
        return bool(result)
    except Exception:  # noqa: BLE001 - caller falls back to the in-process limiter
        return None


async def rate_limit(request: Request, call_next):
    matched = _rule_for(request.method, request.url.path)
    if matched is not None:
        rule_id, limit = matched
        now = time.time()
        key = f"{rule_id}:{_client_ip(request)}:{_account_key(request)}"
        redis_verdict = _redis_allow(key, limit, now)
        if redis_verdict is True:
            pass  # counted in Redis; in-process buckets untouched
        elif redis_verdict is False:
            return _too_many()
        else:  # unconfigured or Redis unreachable: in-process limiter
            if len(_buckets) > _BUCKETS_MAX:
                _prune(now)
            bucket = _buckets[key]
            while bucket and now - bucket[0] > _WINDOW:
                bucket.popleft()
            if len(bucket) >= limit:
                return _too_many()
            bucket.append(now)
    return await call_next(request)


def _too_many() -> JSONResponse:
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests, try again later"},
        headers={"Retry-After": str(_WINDOW)},
    )
