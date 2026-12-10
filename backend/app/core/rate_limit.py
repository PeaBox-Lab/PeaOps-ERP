"""In-process sliding-window rate limiting for credential and abuse-prone endpoints.

Limits are per (rule, client IP, authenticated account when a valid bearer
token is present), so one NATed office does not lock every user out of
account-scoped endpoints, while unauthenticated credential endpoints stay
IP-scoped. ``X-Forwarded-For`` is honoured only when
``PEAOPS_TRUST_PROXY_HEADERS`` is enabled (the production proxy sets it;
direct deployments must not trust client-supplied headers).

This is a per-process limiter: with multiple API workers/replicas each
process counts independently. A shared Redis-backed limiter is tracked for
Phase 4 (see docs/audit/AUDIT_2026-12-10.md); the rule set below is the
contract such a backend must preserve.
"""
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.security.rules import decode_access_token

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


async def rate_limit(request: Request, call_next):
    matched = _rule_for(request.method, request.url.path)
    if matched is not None:
        rule_id, limit = matched
        now = time.time()
        if len(_buckets) > _BUCKETS_MAX:
            _prune(now)
        key = f"{rule_id}:{_client_ip(request)}:{_account_key(request)}"
        bucket = _buckets[key]
        while bucket and now - bucket[0] > _WINDOW:
            bucket.popleft()
        if len(bucket) >= limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests, try again later"},
                headers={"Retry-After": str(_WINDOW)},
            )
        bucket.append(now)
    return await call_next(request)
