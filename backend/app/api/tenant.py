"""Shared tenant-isolation helpers for path-id and body-company checks."""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.models import Account
from app.security.service import is_wildcard, principal_company_id


def require_company_access(principal: dict, company_id: int, message: str = "Cross-company access denied") -> int:
    """Only platform super admins may cross companies; company admins stay tenant-bound."""
    try:
        company_id = int(company_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, "Invalid company identifier") from exc
    if is_wildcard(principal):
        return company_id
    if principal_company_id(principal) != company_id:
        raise HTTPException(403, message)
    return company_id


def entity_for_company(db: Session, model, entity_id: int, principal: dict, label: str = "Record"):
    """Load a by-ID entity and verify it belongs to the authenticated principal's company."""
    obj = db.get(model, entity_id)
    if not obj:
        raise HTTPException(404, f"{label} not found")
    require_company_access(principal, obj.company_id)
    return obj


def validate_account_ids(db: Session, company_id: int, account_ids) -> None:
    """Reject accounts belonging to another company; missing legacy ids are tolerated."""
    ids = {int(x) for x in account_ids if x is not None}
    if not ids:
        return
    rows = db.execute(select(Account.id, Account.company_id).where(Account.id.in_(ids))).all()
    foreign = {row[0] for row in rows if row[1] != company_id}
    if foreign:
        raise HTTPException(404, "One or more accounts were not found for company")
