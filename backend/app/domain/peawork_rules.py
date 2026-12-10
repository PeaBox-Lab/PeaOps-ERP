"""Pure validation and mapping rules for the PeaWork HRMS finance bridge.

PeaWork owns payroll calculation, statutory logic and expense approvals. These
rules only turn a finalized payroll export or a reimbursed claim into a balanced,
account-mapped PeaOps journal specification; they never recalculate salaries,
deductions or claim amounts.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from urllib.parse import urlparse

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
ALLOWED_RUN_STATUSES = frozenset({"finalized", "paid"})
CLAIM_STATUS = "reimbursed"
ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
RUN_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
CLAIM_ID = re.compile(r"^[1-9][0-9]{0,17}$")


@dataclass(frozen=True)
class NormalizedExport:
    run_id: str
    name: str
    currency: str
    entries: tuple[tuple[str, Decimal, Decimal], ...]
    total_debit: Decimal
    total_credit: Decimal


@dataclass(frozen=True)
class NormalizedClaim:
    claim_id: str
    title: str
    category: str
    amount: Decimal
    currency: str
    employee_id: str
    reimbursed_on: str
    description: str
    receipt_url: str


def money(value: Any) -> Decimal:
    try:
        return (Decimal(str(value if value is not None else 0))).quantize(CENT, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid monetary value: {value!r}") from exc


def normalize_base_url(value: str) -> str:
    url = str(value or "").strip().rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("PeaWork base URL must be an http(s) URL")
    if parsed.query or parsed.fragment:
        raise ValueError("PeaWork base URL cannot contain a query string or fragment")
    if parsed.username or parsed.password:
        raise ValueError("PeaWork base URL cannot contain embedded credentials")
    host = (parsed.hostname or "").lower()
    if host in {"localhost"} or host.endswith(".localhost"):
        raise ValueError("PeaWork base URL must not point at a loopback address")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (address.is_private or address.is_loopback or address.is_link_local
                                 or address.is_reserved or address.is_multicast or address.is_unspecified):
        raise ValueError("PeaWork base URL must not point at a private or reserved address")
    return url


def host_matches_allowlist(host: str, entries: list[str]) -> bool:
    """Match a hostname against PEAOPS_PEAWORK_ALLOWED_HOSTS entries.

    Entries are exact hostnames (``hr.example.com``) or wildcard suffixes
    (``*.example.com`` matches any subdomain but not the bare domain).
    An empty entry list means "no allowlist configured" and matches nothing
    here — callers decide what unrestricted means for their context.
    """
    normalized = str(host or "").strip().lower().rstrip(".")
    if not normalized:
        return False
    for entry in entries:
        candidate = str(entry or "").strip().lower().rstrip(".")
        if not candidate:
            continue
        if candidate.startswith("*."):
            if normalized.endswith(candidate[1:]):
                return True
        elif normalized == candidate:
            return True
    return False


def validate_env_name(value: str) -> str:
    name = str(value or "").strip()
    if not ENV_NAME.match(name):
        raise ValueError("credential_env must be a valid environment variable name")
    if not name.startswith("PEAWORK_"):
        raise ValueError("credential_env must start with PEAWORK_ so bridge credentials cannot reference unrelated server secrets")
    return name


def validate_run_id(value: str) -> str:
    run_id = str(value or "").strip()
    if not RUN_ID.match(run_id):
        raise ValueError("run_id contains unsupported characters")
    return run_id


def parse_account_mappings(raw: str | dict[str, Any] | None) -> dict[str, int]:
    if not raw:
        return {}
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict):
        raise ValueError("account_mappings must be a JSON object")
    result: dict[str, int] = {}
    for label, account_id in data.items():
        key = str(label).strip().lower()
        if not key:
            raise ValueError("account_mappings cannot contain an empty label")
        try:
            result[key] = int(account_id)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid account ID for mapping {label!r}") from exc
    return result


def normalize_run_metadata(run: dict[str, Any]) -> dict[str, Any]:
    """Require explicit finality evidence before a run can reach the GL."""
    run_id = validate_run_id(run.get("id") or run.get("run_id"))
    status = str(run.get("status") or "").strip().lower()
    if status not in ALLOWED_RUN_STATUSES:
        raise ValueError(f"PeaWork run must be finalized or paid, not {status or 'unknown'}")
    finalized_at = str(run.get("finalized_at") or "").strip()
    if not finalized_at:
        raise ValueError("PeaWork run has no finalized_at timestamp")
    currency = str(run.get("currency") or "").strip().upper()
    if len(currency) != 3:
        raise ValueError("PeaWork run currency must be a three-letter code")
    pay_date_raw = run.get("pay_date") or run.get("period_end") or finalized_at[:10]
    try:
        pay_date = date.fromisoformat(str(pay_date_raw)[:10])
    except ValueError as exc:
        raise ValueError("PeaWork run pay date is invalid") from exc
    return {
        "id": run_id,
        "name": str(run.get("name") or run_id),
        "status": status,
        "currency": currency,
        "finalized_at": finalized_at,
        "frozen": bool(run.get("frozen", False)),
        "pay_date": pay_date.isoformat(),
        "period_start": str(run.get("period_start") or ""),
        "period_end": str(run.get("period_end") or ""),
    }


def normalize_export(payload: dict[str, Any]) -> NormalizedExport:
    if not isinstance(payload, dict):
        raise ValueError("PeaWork accounting export must be a JSON object")
    if payload.get("balanced") is False:
        raise ValueError("PeaWork accounting export is not balanced")
    run_id = validate_run_id(payload.get("run_id") or payload.get("id"))
    currency = str(payload.get("currency") or "").strip().upper()
    if len(currency) != 3:
        raise ValueError("PeaWork accounting export currency must be a three-letter code")
    entries: list[tuple[str, Decimal, Decimal]] = []
    total_debit = ZERO
    total_credit = ZERO
    rows = payload.get("entries")
    if not isinstance(rows, list) or not rows:
        raise ValueError("PeaWork accounting export has no entries")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("PeaWork accounting export entries must be objects")
        label = str(row.get("account") or "").strip()
        if not label:
            raise ValueError("PeaWork accounting export entry has no account label")
        debit = money(row.get("debit"))
        credit = money(row.get("credit"))
        if debit < ZERO or credit < ZERO:
            raise ValueError(f"Negative amount in PeaWork entry {label!r}")
        if debit > ZERO and credit > ZERO:
            raise ValueError(f"PeaWork entry {label!r} has both debit and credit")
        if debit == ZERO and credit == ZERO:
            continue
        entries.append((label, debit, credit))
        total_debit += debit
        total_credit += credit
    if not entries or total_debit <= ZERO:
        raise ValueError("PeaWork accounting export has no postable amounts")
    if total_debit != total_credit:
        raise ValueError("PeaWork accounting export debits do not equal credits")
    if "total_debit" in payload and money(payload["total_debit"]) != total_debit:
        raise ValueError("PeaWork accounting export debit control total does not match")
    if "total_credit" in payload and money(payload["total_credit"]) != total_credit:
        raise ValueError("PeaWork accounting export credit control total does not match")
    return NormalizedExport(run_id, str(payload.get("name") or run_id), currency,
                            tuple(entries), total_debit.quantize(CENT), total_credit.quantize(CENT))


def resolve_account(label: str, connection: Any, mappings: dict[str, int] | None = None) -> int | None:
    """Map a HRMS account label to a company-owned PeaOps account ID."""
    key = label.strip().lower()
    mapping = mappings if mappings is not None else parse_account_mappings(connection.account_mappings_json)
    if key in mapping:
        return mapping[key]
    if key.startswith("salaries & wages expense"):
        return connection.salary_expense_account_id
    if key.startswith("bank / salary clearing"):
        return connection.salary_clearing_account_id
    if key == "employer statutory contribution expense":
        return connection.employer_statutory_expense_account_id
    if key == "employer statutory contribution payable":
        return connection.employer_statutory_payable_account_id
    if key.endswith("payable"):
        return connection.statutory_payable_account_id
    return None


def idempotency_key(organization_id: str, run_id: str, finalized_at: str) -> str:
    raw = f"peawork:payroll:{organization_id}:{run_id}:{finalized_at}"
    if len(raw) <= 120:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"peawork:payroll:{digest}"


def export_bundle(run: dict[str, Any], export: NormalizedExport, journal_id: int | None = None) -> dict[str, Any]:
    return {
        "run": run,
        "export": {
            "run_id": export.run_id,
            "name": export.name,
            "currency": export.currency,
            "entries": [{"account": label, "debit": str(debit), "credit": str(credit)}
                        for label, debit, credit in export.entries],
            "total_debit": str(export.total_debit),
            "total_credit": str(export.total_credit),
            "balanced": True,
        },
        "journal_entry_id": journal_id,
        "source": "peawork-accounting-export",
    }


def validate_claim_id(value: Any) -> str:
    claim_id = str(value or "").strip()
    if not CLAIM_ID.match(claim_id):
        raise ValueError("claim_id must be a positive integer from PeaWork")
    return claim_id


def normalize_claim(claim: dict[str, Any]) -> NormalizedClaim:
    """Require a terminal reimbursement before a claim can reach the GL."""
    if not isinstance(claim, dict):
        raise ValueError("PeaWork expense claim must be a JSON object")
    claim_id = validate_claim_id(claim.get("id") or claim.get("claim_id"))
    status = str(claim.get("status") or "").strip().lower()
    if status != CLAIM_STATUS:
        raise ValueError(f"PeaWork claim must be reimbursed, not {status or 'unknown'}")
    reimbursed_raw = claim.get("reimbursed_on") or claim.get("updated_at")
    try:
        reimbursed_on = date.fromisoformat(str(reimbursed_raw)[:10]).isoformat()
    except (TypeError, ValueError) as exc:
        raise ValueError("PeaWork claim has no valid reimbursed_on date") from exc
    currency = str(claim.get("currency") or "").strip().upper()
    if len(currency) != 3:
        raise ValueError("PeaWork claim currency must be a three-letter code")
    amount = money(claim.get("amount"))
    if amount <= ZERO:
        raise ValueError("PeaWork claim amount must be greater than zero")
    return NormalizedClaim(
        claim_id=claim_id,
        title=str(claim.get("title") or f"Claim {claim_id}"),
        category=str(claim.get("category") or "general").strip().lower() or "general",
        amount=amount,
        currency=currency,
        employee_id=str(claim.get("employee_id") or ""),
        reimbursed_on=reimbursed_on,
        description=str(claim.get("description") or ""),
        receipt_url=str(claim.get("receipt_url") or ""),
    )


def resolve_claim_expense_account(claim: NormalizedClaim, connection: Any,
                                  mappings: dict[str, int] | None = None) -> int | None:
    mapping = mappings if mappings is not None else parse_account_mappings(connection.expense_category_mappings_json)
    return mapping.get(claim.category) or connection.expense_expense_account_id


def claim_idempotency_key(organization_id: str, claim_id: str, reimbursed_on: str) -> str:
    raw = f"peawork:expense:{organization_id}:{claim_id}:{reimbursed_on}"
    if len(raw) <= 120:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"peawork:expense:{digest}"


def claim_bundle(claim: NormalizedClaim, expense_account_id: int, clearing_account_id: int,
                 journal_id: int | None = None) -> dict[str, Any]:
    return {
        "claim": {
            "id": claim.claim_id,
            "title": claim.title,
            "category": claim.category,
            "amount": str(claim.amount),
            "currency": claim.currency,
            "employee_id": claim.employee_id,
            "status": CLAIM_STATUS,
            "reimbursed_on": claim.reimbursed_on,
            "description": claim.description,
            "receipt_url": claim.receipt_url,
        },
        "entries": [
            {"account": "expense", "account_id": expense_account_id, "debit": str(claim.amount), "credit": "0.00"},
            {"account": "clearing", "account_id": clearing_account_id, "debit": "0.00", "credit": str(claim.amount)},
        ],
        "journal_entry_id": journal_id,
        "source": "peawork-expense-claim",
    }
