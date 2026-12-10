"""Encryption at rest for secrets stored in the database.

Covers the SMTP password, the SSO client secret and MFA TOTP secrets,
which were previously stored verbatim. Values are Fernet-encrypted under a
key derived (PBKDF2, cached per process) from ``PEAOPS_SECRET_KEY`` and
prefixed with ``enc:v1:`` so future rotations can version the scheme.

Backward compatibility: values without the prefix are treated as legacy
plaintext and returned unchanged, so existing rows keep working and are
transparently upgraded the next time they are saved through the API.

Operational note: changing ``PEAOPS_SECRET_KEY`` makes previously stored
secrets undecryptable (the same class of breakage as invalidating all
tokens). Treat key rotation as a credential-rotation event: re-enter SMTP
and SSO secrets and have users re-enrol MFA afterwards.
"""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings

_PREFIX = "enc:v1:"
_SALT = b"peaops-secrets-v1"
_CACHE: dict[str, Fernet] = {}


def _fernet() -> Fernet:
    fingerprint = hashlib.sha256(settings.secret_key.encode()).hexdigest()
    cached = _CACHE.get(fingerprint)
    if cached is None:
        material = hashlib.pbkdf2_hmac(
            "sha256", settings.secret_key.encode(), _SALT, 600_000, dklen=32)
        cached = Fernet(base64.urlsafe_b64encode(material))
        _CACHE.clear()
        _CACHE[fingerprint] = cached
    return cached


def encrypt_secret(value: str | None) -> str | None:
    """Encrypt a secret for storage; empty/None and already-encrypted values pass through."""
    if not value:
        return value
    if value.startswith(_PREFIX):
        return value
    return _PREFIX + _fernet().encrypt(str(value).encode()).decode()


def decrypt_secret(value: str | None) -> str | None:
    """Decrypt a stored secret; legacy plaintext and empty/None pass through."""
    if not value or not isinstance(value, str) or not value.startswith(_PREFIX):
        return value
    try:
        return _fernet().decrypt(value[len(_PREFIX):].encode()).decode()
    except InvalidToken as exc:
        raise ValueError(
            "Stored secret cannot be decrypted; PEAOPS_SECRET_KEY may have changed") from exc
