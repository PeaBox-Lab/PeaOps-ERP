"""Generic OpenID Connect client helpers with state, PKCE and issuer hardening."""
import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

import httpx


def _b64e(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _b64d(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _discover(issuer: str) -> dict:
    configured = (issuer or "").rstrip("/")
    if not configured:
        raise ValueError("SSO issuer is not configured")
    r = httpx.get(f"{configured}/.well-known/openid-configuration", timeout=10)
    r.raise_for_status()
    meta = r.json()
    discovered = (meta.get("issuer") or "").rstrip("/")
    if discovered and discovered != configured:
        raise ValueError("SSO issuer mismatch in discovery document")
    for key in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint"):
        if not meta.get(key):
            raise ValueError(f"SSO discovery document is missing {key}")
    return meta


def _fingerprint(issuer: str, client_id: str, redirect_uri: str) -> str:
    raw = "\x1f".join([issuer.rstrip("/"), client_id, redirect_uri]).encode()
    return hashlib.sha256(raw).hexdigest()[:20]


def create_state(secret: str, issuer: str, client_id: str, redirect_uri: str,
                 ttl_seconds: int = 300, now: int | None = None) -> tuple[str, str, str]:
    """Return (state, code_verifier, code_challenge).

    The state is signed with the application secret and bound to the configured
    issuer/client/redirect URI. The PKCE verifier is derived from a random nonce
    inside that signed state, so it never needs to be stored server-side or sent
    to the browser.
    """
    issued = int(now or time.time())
    nonce = secrets.token_urlsafe(24)
    payload = {"n": nonce, "iat": issued, "exp": issued + ttl_seconds,
               "c": _fingerprint(issuer, client_id, redirect_uri)}
    body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
    signature = _b64e(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest())
    verifier = _b64e(hmac.new(secret.encode(), f"pkce:{nonce}".encode(), hashlib.sha256).digest())
    challenge = _b64e(hashlib.sha256(verifier.encode()).digest())
    return f"{body}.{signature}", verifier, challenge


def validate_state(state: str, secret: str, issuer: str, client_id: str, redirect_uri: str,
                   now: int | None = None) -> tuple[str, str]:
    """Validate a callback state and return (code_verifier, nonce)."""
    try:
        body_b64, signature = state.split(".")
        expected = _b64e(hmac.new(secret.encode(), body_b64.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, signature):
            raise ValueError("Invalid SSO state signature")
        payload = json.loads(_b64d(body_b64))
        current = int(now or time.time())
        if int(payload["exp"]) <= current:
            raise ValueError("SSO state expired")
        if int(payload["iat"]) > current + 60:
            raise ValueError("SSO state issued in the future")
        if payload["c"] != _fingerprint(issuer, client_id, redirect_uri):
            raise ValueError("SSO state does not match the current configuration")
        nonce = str(payload["n"])
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(str(exc) or "Invalid SSO state") from exc
    verifier = _b64e(hmac.new(secret.encode(), f"pkce:{nonce}".encode(), hashlib.sha256).digest())
    return verifier, nonce


def validate_id_token(id_token: str | None, issuer: str, client_id: str, nonce: str | None = None) -> dict:
    """Validate the standard claims of an OIDC id_token returned by the token endpoint."""
    if not id_token:
        return {}
    try:
        _, payload_b64, _ = id_token.split(".")
        claims = json.loads(_b64d(payload_b64))
        if (claims.get("iss") or "").rstrip("/") != issuer.rstrip("/"):
            raise ValueError("SSO id_token issuer mismatch")
        audience = claims.get("aud")
        audiences = [audience] if isinstance(audience, str) else list(audience or [])
        if client_id not in audiences:
            raise ValueError("SSO id_token audience mismatch")
        if int(claims["exp"]) <= int(time.time()):
            raise ValueError("SSO id_token expired")
        if nonce and claims.get("nonce") != nonce:
            raise ValueError("SSO id_token nonce mismatch")
        return claims
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(str(exc) or "Invalid SSO id_token") from exc


def auth_url(issuer: str, client_id: str, redirect_uri: str, scopes: str, state: str,
             code_challenge: str | None = None) -> str:
    meta = _discover(issuer)
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scopes,
        "state": state,
    }
    if code_challenge:
        params["code_challenge"] = code_challenge
        params["code_challenge_method"] = "S256"
    return f"{meta['authorization_endpoint']}?{urlencode(params)}"


def exchange_code(issuer: str, client_id: str, client_secret: str, redirect_uri: str, code: str,
                  code_verifier: str | None = None, nonce: str | None = None) -> dict:
    meta = _discover(issuer)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    if code_verifier:
        data["code_verifier"] = code_verifier
    r = httpx.post(meta["token_endpoint"], data=data, timeout=10)
    r.raise_for_status()
    tokens = r.json()
    validate_id_token(tokens.get("id_token"), issuer, client_id, nonce)
    return tokens


def userinfo(issuer: str, access_token: str) -> dict:
    meta = _discover(issuer)
    r = httpx.get(meta["userinfo_endpoint"], headers={"Authorization": f"Bearer {access_token}"}, timeout=10)
    r.raise_for_status()
    return r.json()
