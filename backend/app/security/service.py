

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.timeutil import utcnow
from app.domain.models import AuthSession, RolePermission, User, UserRole

from .rules import authorize, decode_access_token

bearer=HTTPBearer(auto_error=False)


def validate_access_session(db: Session, payload: dict) -> dict:
    """An access token is only usable while its issuing session is still active."""
    session = db.scalar(select(AuthSession).where(AuthSession.token_id == payload["jti"]))
    if not session or session.revoked_at or session.expires_at <= utcnow():
        raise ValueError("Access session is no longer active")
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Access token subject is invalid") from exc
    account = db.get(User, user_id)
    if not account or not account.active:
        raise ValueError("User account is not active")
    return payload


def principal_from_token(db: Session, token: str) -> dict:
    try:
        payload = decode_access_token(token, settings.secret_key)
        return validate_access_session(db, payload)
    except (ValueError, KeyError) as exc:
        raise HTTPException(401, str(exc) or "Invalid access token") from exc


def current_principal(credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
                      db: Session = Depends(get_db)):
    if not credentials:
        raise HTTPException(401, 'Authentication required')
    return principal_from_token(db, credentials.credentials)


def require_permission(permission: str):
    def dependency(principal=Depends(current_principal)):
        try:
            authorize(set(principal.get('permissions', [])), permission)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        return principal
    return dependency


def is_wildcard(principal: dict) -> bool:
    """Only platform admins may cross tenant boundaries; company admins stay tenant-bound."""
    perms = set(principal.get('permissions', []))
    return 'super_admin:*' in perms


def principal_company_id(principal: dict) -> int | None:
    try:
        return int(principal.get('company_id'))
    except (TypeError, ValueError):
        return None


def permissions_for_user(db: Session, user_id: int):
    q = (select(RolePermission.permission).join(UserRole, UserRole.role_id == RolePermission.role_id)
         .where(UserRole.user_id == user_id))
    return sorted(set(db.scalars(q).all()))
