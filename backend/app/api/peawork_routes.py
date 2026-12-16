"""PeaWork HRMS → PeaOps finance bridge.

PeaWork remains the source of truth for employees, payroll calculation,
statutory rules, payslips and approvals. PeaOps consumes only finalized
accounting exports and turns them into source-keyed, reversible GL journals.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.finance_routes import _audit, _post_source_journal
from app.api.tenant import require_company_access
from app.core.config import settings
from app.core.db import get_db
from app.core.timeutil import utcnow
from app.domain.models import (
    Account,
    Company,
    IntegrationEvent,
    JournalEntry,
    PeaworkConnection,
)
from app.domain.peawork_rules import (
    claim_bundle,
    claim_idempotency_key,
    export_bundle,
    host_matches_allowlist,
    idempotency_key,
    normalize_base_url,
    normalize_claim,
    normalize_export,
    normalize_run_metadata,
    parse_account_mappings,
    resolve_account,
    resolve_claim_expense_account,
    validate_claim_id,
    validate_env_name,
    validate_run_id,
)
from app.security.service import require_permission

router = APIRouter(prefix="/api/v1/integrations/peawork", tags=["peawork-integration"])

PROCESS_TYPE = "peawork_payroll"
SOURCE_TYPE = "peawork_payroll_run"
CLAIM_PROCESS_TYPE = "peawork_expense_claim"
CLAIM_SOURCE_TYPE = "peawork_expense_claim"


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------
class ConnectionIn(BaseModel):
    company_id: int
    base_url: str = Field(min_length=8, max_length=255)
    organization_id: str = Field(min_length=8, max_length=80)
    credential_env: str = Field(min_length=2, max_length=120)
    salary_expense_account_id: int | None = None
    statutory_payable_account_id: int | None = None
    employer_statutory_expense_account_id: int | None = None
    employer_statutory_payable_account_id: int | None = None
    salary_clearing_account_id: int | None = None
    expense_expense_account_id: int | None = None
    expense_payable_account_id: int | None = None
    account_mappings: dict[str, int] = Field(default_factory=dict)
    expense_category_mappings: dict[str, int] = Field(default_factory=dict)
    active: bool = True


class CompanyIn(BaseModel):
    company_id: int


class PullIn(BaseModel):
    company_id: int
    run_id: str = Field(min_length=8, max_length=80)
    posting_date: date | None = None


class ImportIn(BaseModel):
    company_id: int
    run: dict[str, Any]
    export: dict[str, Any]
    posting_date: date | None = None


class ClaimPullIn(BaseModel):
    company_id: int
    claim_id: int
    posting_date: date | None = None


class ClaimImportIn(BaseModel):
    company_id: int
    claim: dict[str, Any]
    posting_date: date | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _connection_view(connection: PeaworkConnection) -> dict[str, Any]:
    try:
        mappings = parse_account_mappings(connection.account_mappings_json)
    except ValueError:
        mappings = {}
    try:
        category_mappings = parse_account_mappings(connection.expense_category_mappings_json)
    except ValueError:
        category_mappings = {}
    return {
        "id": connection.id,
        "company_id": connection.company_id,
        "base_url": connection.base_url,
        "organization_id": connection.organization_id,
        "credential_env": connection.credential_env,
        "salary_expense_account_id": connection.salary_expense_account_id,
        "statutory_payable_account_id": connection.statutory_payable_account_id,
        "employer_statutory_expense_account_id": connection.employer_statutory_expense_account_id,
        "employer_statutory_payable_account_id": connection.employer_statutory_payable_account_id,
        "salary_clearing_account_id": connection.salary_clearing_account_id,
        "expense_expense_account_id": connection.expense_expense_account_id,
        "expense_payable_account_id": connection.expense_payable_account_id,
        "account_mappings": mappings,
        "expense_category_mappings": category_mappings,
        "active": connection.active,
        "last_success_at": connection.last_success_at.isoformat() if connection.last_success_at else None,
    }


def _get_connection(db: Session, company_id: int) -> PeaworkConnection:
    connection = db.scalar(select(PeaworkConnection).where(PeaworkConnection.company_id == company_id))
    if not connection:
        raise HTTPException(404, "PeaWork connection is not configured for this company")
    return connection


def _require_company_accounts(db: Session, company_id: int, account_ids: list[int | None]) -> list[int]:
    ids = {int(value) for value in account_ids if value is not None}
    if not ids:
        return []
    found = set(db.scalars(select(Account.id).where(Account.company_id == company_id, Account.id.in_(ids))).all())
    missing = ids - found
    if missing:
        raise HTTPException(404, "One or more PeaOps accounts were not found for company")
    return sorted(ids)


def _validate_egress(connection: PeaworkConnection) -> None:
    """Block SSRF to non-public addresses via the tenant-configured base URL.

    Defence in depth beyond the save-time literal-IP checks in
    ``normalize_base_url``: resolves the hostname now and rejects any
    private/loopback/link-local/reserved result (DNS-rebinding to internal
    services or cloud metadata). Hosts explicitly allowlisted via
    ``PEAOPS_PEAWORK_ALLOWED_HOSTS`` are trusted by the operator and may
    resolve privately (the normal on-prem compose service-name case); when
    an allowlist is configured, non-matching hosts are rejected outright.
    Residual TOCTOU between resolution here and httpx's own resolution is
    documented in docs/INTEGRATION.md.
    """
    parsed = urlparse(connection.base_url)
    host = (parsed.hostname or "").lower()
    if not host:
        raise HTTPException(400, "PeaWork base URL has no host")
    entries = [item for item in (part.strip() for part in settings.peawork_allowed_hosts.split(",")) if item]
    if entries:
        if not host_matches_allowlist(host, entries):
            raise HTTPException(409, "PeaWork host is not in PEAOPS_PEAWORK_ALLOWED_HOSTS")
        return
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as exc:
        raise HTTPException(502, "PeaWork host cannot be resolved") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if (address.is_private or address.is_loopback or address.is_link_local
                or address.is_reserved or address.is_multicast or address.is_unspecified):
            raise HTTPException(
                409,
                "PeaWork base URL resolves to a non-public address; "
                "allowlist the host via PEAOPS_PEAWORK_ALLOWED_HOSTS for internal HRMS deployments")


def _fetch_json(connection: PeaworkConnection, path: str) -> Any:
    """Fetch a PeaWork API payload with the configured service-user token."""
    token = os.getenv(connection.credential_env)
    if not token:
        raise HTTPException(409, f"Environment variable {connection.credential_env} is not set on the API server")
    _validate_egress(connection)
    try:
        response = httpx.get(
            f"{connection.base_url}{path}",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=20.0,
            follow_redirects=False,
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"PeaWork returned HTTP {exc.response.status_code}") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"PeaWork API request failed: {exc}") from exc


def _map_entries(db: Session, connection: PeaworkConnection, export) -> tuple[list[tuple[int, Decimal, str]], list[tuple[int, Decimal, str]]]:
    mappings = parse_account_mappings(connection.account_mappings_json)
    debits: list[tuple[int, Decimal, str]] = []
    credit_lines: list[tuple[int, Decimal, str]] = []
    for label, debit, credit in export.entries:
        account_id = resolve_account(label, connection, mappings)
        if not account_id:
            raise HTTPException(409, f"No PeaOps account is mapped for PeaWork account {label!r}")
        memo = f"PeaWork: {label}"
        if debit > 0:
            debits.append((account_id, debit, memo))
        if credit > 0:
            credit_lines.append((account_id, credit, memo))
    _require_company_accounts(db, connection.company_id, [row[0] for row in debits + credit_lines])
    return debits, credit_lines


def _map_claim(db: Session, connection: PeaworkConnection, claim) -> tuple[int, int]:
    mappings = parse_account_mappings(connection.expense_category_mappings_json)
    expense_id = resolve_claim_expense_account(claim, connection, mappings)
    clearing_id = connection.salary_clearing_account_id or connection.expense_payable_account_id
    if not expense_id or not clearing_id:
        raise HTTPException(409, "Configure a default expense account and a reimbursement clearing account")
    _require_company_accounts(db, connection.company_id, [expense_id, clearing_id])
    return expense_id, clearing_id


def _event_view(event: IntegrationEvent, replay: bool = False) -> dict[str, Any]:
    try:
        details = json.loads(event.details or "{}")
    except ValueError:
        details = {}
    try:
        journal_id = int(event.result_id) if event.result_id else None
    except ValueError:
        journal_id = None
    return {
        "replay": replay,
        "event_id": event.id,
        "idempotency_key": event.idempotency_key,
        "status": event.status,
        "journal_entry_id": journal_id,
        "run": details.get("run", {}),
        "export": details.get("export", {}),
        "completed_at": event.completed_at.isoformat() if event.completed_at else None,
    }


def _post_payroll_bundle(db: Session, connection: PeaworkConnection, run_raw: dict[str, Any],
                         export_raw: dict[str, Any], posting_date: date | None, actor: str = "system") -> dict[str, Any]:
    if not connection.active:
        raise HTTPException(409, "PeaWork connection is inactive")
    try:
        run = normalize_run_metadata(run_raw)
        export = normalize_export(export_raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if run["id"] != export.run_id:
        raise HTTPException(400, "Payroll run ID does not match the accounting export")
    company = db.get(Company, connection.company_id)
    if not company or run["currency"] != company.base_currency.upper():
        raise HTTPException(400, f"Payroll currency {run['currency']} does not match company currency {company.base_currency if company else '?'}")
    try:
        at_date = posting_date or date.fromisoformat(run["pay_date"])
    except ValueError as exc:
        raise HTTPException(400, "Payroll posting date is invalid") from exc

    key = idempotency_key(connection.organization_id, run["id"], run["finalized_at"])
    existing = db.scalar(select(IntegrationEvent).where(
        IntegrationEvent.company_id == connection.company_id,
        IntegrationEvent.idempotency_key == key,
    ))
    if existing:
        if existing.status == "completed":
            return _event_view(existing, True)
        raise HTTPException(409, "An integration attempt for this payroll revision is already processing")
    prior = db.scalar(select(JournalEntry.id).where(
        JournalEntry.company_id == connection.company_id,
        JournalEntry.source_type == SOURCE_TYPE,
        JournalEntry.source_id == run["id"],
    ))
    if prior:
        raise HTTPException(409, "Payroll run is already posted; reverse its journal before posting a revised finalization")

    debits, credit_lines = _map_entries(db, connection, export)
    event = IntegrationEvent(company_id=connection.company_id, idempotency_key=key,
                             process_type=PROCESS_TYPE, source_type=SOURCE_TYPE,
                             source_id=run["id"], status="processing")
    db.add(event)
    db.flush()

    entry = _post_source_journal(
        db, connection.company_id, at_date,
        f"PAYROLL-{run['name'][:40]}", f"PeaWork payroll run {run['name']}",
        debits, credit_lines, source_type=SOURCE_TYPE, source_id=run["id"], actor=actor,
    )
    if entry is None:
        raise HTTPException(409, "Payroll run was claimed by a concurrent integration; retry after it completes")
    journal_id = entry.id

    details = json.dumps(export_bundle(run, export, journal_id), sort_keys=True, default=str)
    event.status = "completed"
    event.result_type = "journal_entry"
    event.result_id = str(journal_id)
    event.details = details
    event.completed_at = utcnow()
    connection.last_success_at = utcnow()
    _audit(db, "import_payroll", SOURCE_TYPE, run["id"], f"journal_entry={journal_id}", actor=actor, company_id=connection.company_id)
    db.commit()
    db.refresh(event)
    return _event_view(event)


def _post_claim_bundle(db: Session, connection: PeaworkConnection, claim_raw: dict[str, Any],
                       posting_date: date | None, actor: str = "system") -> dict[str, Any]:
    if not connection.active:
        raise HTTPException(409, "PeaWork connection is inactive")
    source_org = str(claim_raw.get("org_id") or "").strip()
    if source_org and source_org != connection.organization_id:
        raise HTTPException(400, "PeaWork claim belongs to a different organisation")
    try:
        claim = normalize_claim(claim_raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    company = db.get(Company, connection.company_id)
    if not company or claim.currency != company.base_currency.upper():
        raise HTTPException(400, f"Claim currency {claim.currency} does not match company currency {company.base_currency if company else '?'}")
    try:
        at_date = posting_date or date.fromisoformat(claim.reimbursed_on)
    except ValueError as exc:
        raise HTTPException(400, "Claim reimbursement date is invalid") from exc

    key = claim_idempotency_key(connection.organization_id, claim.claim_id, claim.reimbursed_on)
    existing = db.scalar(select(IntegrationEvent).where(
        IntegrationEvent.company_id == connection.company_id,
        IntegrationEvent.idempotency_key == key,
    ))
    if existing:
        if existing.status == "completed":
            return _event_view(existing, True)
        raise HTTPException(409, "An integration attempt for this claim is already processing")
    prior = db.scalar(select(JournalEntry.id).where(
        JournalEntry.company_id == connection.company_id,
        JournalEntry.source_type == CLAIM_SOURCE_TYPE,
        JournalEntry.source_id == claim.claim_id,
    ))
    if prior:
        raise HTTPException(409, "Expense claim is already posted; reverse its journal before posting a revision")

    expense_id, clearing_id = _map_claim(db, connection, claim)
    event = IntegrationEvent(company_id=connection.company_id, idempotency_key=key,
                             process_type=CLAIM_PROCESS_TYPE, source_type=CLAIM_SOURCE_TYPE,
                             source_id=claim.claim_id, status="processing")
    db.add(event)
    db.flush()

    entry = _post_source_journal(
        db, connection.company_id, at_date, f"REIMB-{claim.claim_id}",
        f"PeaWork expense claim {claim.title}",
        [(expense_id, claim.amount, f"PeaWork expense: {claim.category}")],
        [(clearing_id, claim.amount, f"PeaWork reimbursement: claim {claim.claim_id}")],
        source_type=CLAIM_SOURCE_TYPE, source_id=claim.claim_id, actor=actor,
    )
    if entry is None:
        raise HTTPException(409, "Expense claim was claimed by a concurrent integration; retry after it completes")

    details = json.dumps(claim_bundle(claim, expense_id, clearing_id, entry.id), sort_keys=True, default=str)
    event.status = "completed"
    event.result_type = "journal_entry"
    event.result_id = str(entry.id)
    event.details = details
    event.completed_at = utcnow()
    connection.last_success_at = utcnow()
    _audit(db, "import_expense_claim", CLAIM_SOURCE_TYPE, claim.claim_id, f"journal_entry={entry.id}", actor=actor, company_id=connection.company_id)
    db.commit()
    db.refresh(event)
    return _event_view(event)


# ---------------------------------------------------------------------------
# Connection endpoints
# ---------------------------------------------------------------------------
@router.post("/connections")
def save_connection(data: ConnectionIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("integration:operate"))):
    company_id = require_company_access(principal, data.company_id)
    try:
        base_url = normalize_base_url(data.base_url)
        credential_env = validate_env_name(data.credential_env)
        mappings = parse_account_mappings(data.account_mappings)
        category_mappings = parse_account_mappings(data.expense_category_mappings)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    account_ids = [data.salary_expense_account_id, data.statutory_payable_account_id,
                   data.employer_statutory_expense_account_id,
                   data.employer_statutory_payable_account_id, data.salary_clearing_account_id,
                   data.expense_expense_account_id, data.expense_payable_account_id]
    _require_company_accounts(db, company_id,
                              account_ids + list(mappings.values()) + list(category_mappings.values()))

    connection = _get_connection(db, company_id) if db.scalar(
        select(PeaworkConnection.id).where(PeaworkConnection.company_id == company_id)) else PeaworkConnection(company_id=company_id)
    connection.base_url = base_url
    connection.organization_id = data.organization_id.strip()
    connection.credential_env = credential_env
    connection.salary_expense_account_id = data.salary_expense_account_id
    connection.statutory_payable_account_id = data.statutory_payable_account_id
    connection.employer_statutory_expense_account_id = data.employer_statutory_expense_account_id
    connection.employer_statutory_payable_account_id = data.employer_statutory_payable_account_id
    connection.salary_clearing_account_id = data.salary_clearing_account_id
    connection.expense_expense_account_id = data.expense_expense_account_id
    connection.expense_payable_account_id = data.expense_payable_account_id
    connection.account_mappings_json = json.dumps(mappings, sort_keys=True)
    connection.expense_category_mappings_json = json.dumps(category_mappings, sort_keys=True)
    connection.active = data.active
    db.add(connection)
    db.commit()
    db.refresh(connection)
    return _connection_view(connection)


@router.get("/connections")
def list_connections(company_id: int = Query(...), db: Session = Depends(get_db),
                     principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return [_connection_view(row) for row in db.scalars(
        select(PeaworkConnection).where(PeaworkConnection.company_id == company_id)).all()]


@router.post("/connections/test")
def check_connection(data: CompanyIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("integration:operate"))):
    company_id = require_company_access(principal, data.company_id)
    connection = _get_connection(db, company_id)
    runs = _fetch_json(connection, "/api/v1/payroll-runs")
    if not isinstance(runs, list):
        raise HTTPException(502, "PeaWork payroll-run response is not a list")
    connection.last_success_at = utcnow()
    db.commit()
    return {"ok": True, "organization_id": connection.organization_id, "run_count": len(runs)}


# ---------------------------------------------------------------------------
# Payroll run endpoints
# ---------------------------------------------------------------------------
@router.post("/payroll-runs/pull")
def pull_payroll_run(data: PullIn, db: Session = Depends(get_db),
                     principal=Depends(require_permission("integration:operate")),
                     _finance=Depends(require_permission("finance:post"))):
    company_id = require_company_access(principal, data.company_id)
    connection = _get_connection(db, company_id)
    try:
        run_id = validate_run_id(data.run_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    runs = _fetch_json(connection, "/api/v1/payroll-runs")
    run = next((row for row in runs if isinstance(row, dict) and str(row.get("id")) == run_id), None) if isinstance(runs, list) else None
    if not run:
        raise HTTPException(404, "Payroll run was not found in PeaWork")
    export = _fetch_json(connection, f"/api/v1/payroll-runs/{quote(run_id, safe='')}/accounting-export")
    return _post_payroll_bundle(db, connection, run, export, data.posting_date, actor=str(principal["sub"]))


@router.post("/payroll-runs/import")
def import_payroll_run(data: ImportIn, db: Session = Depends(get_db),
                       principal=Depends(require_permission("integration:operate")),
                       _finance=Depends(require_permission("finance:post"))):
    company_id = require_company_access(principal, data.company_id)
    connection = _get_connection(db, company_id)
    return _post_payroll_bundle(db, connection, data.run, data.export, data.posting_date, actor=str(principal["sub"]))


@router.get("/payroll-runs")
def list_payroll_runs(company_id: int = Query(...), db: Session = Depends(get_db),
                      principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    events = db.scalars(select(IntegrationEvent).where(
        IntegrationEvent.company_id == company_id,
        IntegrationEvent.process_type == PROCESS_TYPE,
    ).order_by(IntegrationEvent.id.desc())).all()
    rows = []
    for event in events:
        try:
            details = json.loads(event.details or "{}")
        except ValueError:
            details = {}
        run = details.get("run", {})
        rows.append({
            "id": event.source_id,
            "run_id": event.source_id,
            "name": run.get("name", event.source_id),
            "status": event.status,
            "currency": run.get("currency", ""),
            "period_start": run.get("period_start", ""),
            "period_end": run.get("period_end", ""),
            "journal_entry_id": event.result_id,
            "completed_at": event.completed_at.isoformat() if event.completed_at else None,
        })
    return rows


@router.get("/payroll-runs/{run_id}/export")
def export_payroll_run(run_id: str, company_id: int = Query(...), db: Session = Depends(get_db),
                       principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    event = db.scalar(select(IntegrationEvent).where(
        IntegrationEvent.company_id == company_id,
        IntegrationEvent.process_type == PROCESS_TYPE,
        IntegrationEvent.source_type == SOURCE_TYPE,
        IntegrationEvent.source_id == run_id,
        IntegrationEvent.status == "completed",
    ).order_by(IntegrationEvent.id.desc()))
    if not event:
        raise HTTPException(404, "No completed PeaWork payroll bridge exists for this run")
    try:
        details = json.loads(event.details or "{}")
    except ValueError as exc:
        raise HTTPException(500, "Stored payroll bridge payload is invalid") from exc
    return {"company_id": company_id, "idempotency_key": event.idempotency_key, **details}


# ---------------------------------------------------------------------------
# Expense claim endpoints
# ---------------------------------------------------------------------------
@router.post("/expense-claims/pull")
def pull_expense_claim(data: ClaimPullIn, db: Session = Depends(get_db),
                       principal=Depends(require_permission("integration:operate")),
                       _finance=Depends(require_permission("finance:post"))):
    company_id = require_company_access(principal, data.company_id)
    connection = _get_connection(db, company_id)
    try:
        claim_id = validate_claim_id(data.claim_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    claim = _fetch_json(connection, f"/api/v2/expense_claims/{quote(claim_id, safe='')}")
    if not isinstance(claim, dict):
        raise HTTPException(502, "PeaWork expense-claim response is not an object")
    return _post_claim_bundle(db, connection, claim, data.posting_date, actor=str(principal["sub"]))


@router.post("/expense-claims/import")
def import_expense_claim(data: ClaimImportIn, db: Session = Depends(get_db),
                         principal=Depends(require_permission("integration:operate")),
                         _finance=Depends(require_permission("finance:post"))):
    company_id = require_company_access(principal, data.company_id)
    connection = _get_connection(db, company_id)
    return _post_claim_bundle(db, connection, data.claim, data.posting_date, actor=str(principal["sub"]))


@router.get("/expense-claims")
def list_expense_claims(company_id: int = Query(...), db: Session = Depends(get_db),
                        principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    events = db.scalars(select(IntegrationEvent).where(
        IntegrationEvent.company_id == company_id,
        IntegrationEvent.process_type == CLAIM_PROCESS_TYPE,
    ).order_by(IntegrationEvent.id.desc())).all()
    rows = []
    for event in events:
        try:
            details = json.loads(event.details or "{}")
        except ValueError:
            details = {}
        claim = details.get("claim", {})
        rows.append({
            "claim_id": event.source_id,
            "title": claim.get("title", event.source_id),
            "category": claim.get("category", ""),
            "amount": claim.get("amount", ""),
            "currency": claim.get("currency", ""),
            "status": event.status,
            "reimbursed_on": claim.get("reimbursed_on", ""),
            "journal_entry_id": event.result_id,
            "completed_at": event.completed_at.isoformat() if event.completed_at else None,
        })
    return rows


@router.get("/expense-claims/{claim_id}/export")
def export_expense_claim(claim_id: str, company_id: int = Query(...), db: Session = Depends(get_db),
                         principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    try:
        claim_id = validate_claim_id(claim_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    event = db.scalar(select(IntegrationEvent).where(
        IntegrationEvent.company_id == company_id,
        IntegrationEvent.process_type == CLAIM_PROCESS_TYPE,
        IntegrationEvent.source_type == CLAIM_SOURCE_TYPE,
        IntegrationEvent.source_id == claim_id,
        IntegrationEvent.status == "completed",
    ).order_by(IntegrationEvent.id.desc()))
    if not event:
        raise HTTPException(404, "No completed PeaWork expense-claim bridge exists for this claim")
    try:
        details = json.loads(event.details or "{}")
    except ValueError as exc:
        raise HTTPException(500, "Stored expense-claim bridge payload is invalid") from exc
    return {"company_id": company_id, "idempotency_key": event.idempotency_key, **details}
