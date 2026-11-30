"""SSO state, PKCE and issuer validation rules."""
import base64
import json
import time

import pytest

from app.services.oidc import create_state, validate_id_token, validate_state

SECRET = "a-test-secret-key-with-more-than-32-characters"
ISSUER = "https://idp.example.com/tenant"
CLIENT = "peaops"
REDIRECT = "https://erp.example.com/api/v1/auth/sso/callback"


def test_state_is_pkce_bound_and_single_configuration():
    state, verifier, challenge = create_state(SECRET, ISSUER, CLIENT, REDIRECT, now=1000)
    assert validate_state(state, SECRET, ISSUER, CLIENT, REDIRECT, now=1010)[0] == verifier
    with pytest.raises(ValueError, match="signature"):
        validate_state(state + "x", SECRET, ISSUER, CLIENT, REDIRECT, now=1010)
    with pytest.raises(ValueError, match="expired"):
        validate_state(state, SECRET, ISSUER, CLIENT, REDIRECT, now=2000)
    with pytest.raises(ValueError, match="configuration"):
        validate_state(state, SECRET, ISSUER, "other-client", REDIRECT, now=1010)

    import hashlib
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert challenge == expected


def test_id_token_claims_validate_issuer_audience_and_nonce():
    def token(**claims):
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return f"header.{payload}.signature"

    valid = token(iss=ISSUER, aud=[CLIENT, "other"], exp=int(time.time()) + 60, nonce="abc")
    assert validate_id_token(valid, ISSUER, CLIENT, "abc")["nonce"] == "abc"
    with pytest.raises(ValueError, match="issuer"):
        validate_id_token(token(iss="https://evil.example", aud=CLIENT,
                                exp=int(time.time()) + 60), ISSUER, CLIENT)
    with pytest.raises(ValueError, match="audience"):
        validate_id_token(token(iss=ISSUER, aud="someone-else",
                                exp=int(time.time()) + 60), ISSUER, CLIENT)
    with pytest.raises(ValueError, match="nonce"):
        validate_id_token(valid, ISSUER, CLIENT, "different")
