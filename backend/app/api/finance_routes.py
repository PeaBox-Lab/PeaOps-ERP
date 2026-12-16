"""Phase 1 SME finance core: subledger-to-GL, bank reconciliation, budgets,
cash flow, multi-currency, fixed-asset GL linkage and credit/debit notes.

All generated journals carry source metadata, are linked idempotently through
``DocumentLink`` and pass the same closed-period guard as manual journals.
"""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.tenant import entity_for_company, require_company_access, validate_account_ids
from app.core.db import get_db
from app.core.timeutil import business_date, utcnow
from app.domain.models import (
    Account,
    AuditEvent,
    BankAccount,
    BankReconciliation,
    BankStatementLine,
    Budget,
    Company,
    CreditDebitNote,
    Currency,
    DocumentLink,
    ExchangeRate,
    FixedAsset,
    GoodsReceipt,
    Invoice,
    JournalEntry,
    JournalLine,
    Payment,
    PostingProfile,
    PurchaseOrderLine,
)
from app.domain.period_guard import find_blocked_period
from app.security.service import require_permission

router = APIRouter(prefix="/api/v1/finance", tags=["finance-core"])

ZERO = Decimal("0.00")
POSTED_STATUSES = ("posted", "reversed")


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------
class CurrencyIn(BaseModel):
    company_id: int
    code: str = Field(min_length=3, max_length=3)
    name: str = Field(min_length=2, max_length=80)
    symbol: str = ""
    decimal_places: int = Field(default=2, ge=0, le=6)


class ExchangeRateIn(BaseModel):
    company_id: int
    from_currency: str = Field(min_length=3, max_length=3)
    to_currency: str = Field(min_length=3, max_length=3)
    rate: Decimal = Field(gt=0)
    effective_date: date
    source: str = "manual"


class BudgetIn(BaseModel):
    company_id: int
    name: str = Field(min_length=2, max_length=120)
    account_id: int
    cost_center: str = ""
    period_start: date
    period_end: date
    amount: Decimal = Field(ge=0)
    alert_threshold: int = Field(default=80, ge=1, le=200)


class StatementLineIn(BaseModel):
    company_id: int
    bank_account_id: int
    reconciliation_id: int | None = None
    statement_date: date
    description: str = Field(min_length=1, max_length=240)
    reference: str = ""
    amount: Decimal = Field(gt=0)
    direction: Literal["debit", "credit"] = "credit"
    currency: str = Field(default="INR", min_length=3, max_length=3)


class AutoMatchIn(BaseModel):
    tolerance_days: int = Field(default=3, ge=0, le=90)
    auto_post_unmatched: bool = False
    clearing_account_id: int | None = None


class NoteIn(BaseModel):
    company_id: int
    source_invoice_id: int | None = None
    note_type: Literal["credit", "debit"]
    number: str | None = None
    note_date: date = Field(default_factory=business_date)
    amount: Decimal = Field(gt=0)
    reason: str = ""


class NotePostIn(BaseModel):
    ar_account_id: int | None = None
    revenue_account_id: int | None = None


class SyncIn(BaseModel):
    company_id: int
    as_of: date | None = None
    include_invoices: bool = True
    include_payments: bool = True
    include_grns: bool = True


class RevalueIn(BaseModel):
    company_id: int
    as_of: date
    base_currency: str | None = None
    fx_gain_account_id: int | None = None
    fx_loss_account_id: int | None = None


class AssetGlIn(BaseModel):
    asset_account_id: int | None = None
    accumulated_depreciation_account_id: int | None = None
    depreciation_expense_account_id: int | None = None
    impairment_loss: Decimal | None = Field(default=None, ge=0)


class CapitalizeIn(BaseModel):
    asset_account_id: int | None = None
    payable_account_id: int | None = None


class DepreciateIn(BaseModel):
    months: int = Field(default=1, ge=1, le=600)
    depreciation_date: date = Field(default_factory=business_date)
    expense_account_id: int | None = None
    accumulated_account_id: int | None = None


class DisposeIn(BaseModel):
    disposal_date: date
    proceeds: Decimal = Field(default=ZERO, ge=0)
    bank_account_id: int | None = None
    gain_account_id: int | None = None
    loss_account_id: int | None = None


class ReverseIn(BaseModel):
    reversal_date: date = Field(default_factory=business_date)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------
def _money(value: Decimal | int | str | None) -> Decimal:
    return (Decimal(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _audit(db: Session, action: str, entity_type: str, entity_id: int | str, details: str = "", actor: str = "system", company_id: int | None = None) -> None:
    db.add(AuditEvent(company_id=company_id, actor=actor, action=action, entity_type=entity_type, entity_id=str(entity_id), details=details))


def _require_open_period(db: Session, company_id: int, at_date: date) -> None:
    blocked = find_blocked_period(db, company_id, at_date)
    if blocked:
        raise HTTPException(409, f"Period {blocked.code} is {blocked.status}; postings on {at_date} are not allowed")


def _profile(db: Session, company_id: int, kind: str) -> PostingProfile | None:
    return db.scalar(select(PostingProfile).where(PostingProfile.company_id == company_id, PostingProfile.profile_type == kind))


def _resolve_account(db: Session, company_id: int, explicit: int | None, profile_attr: str,
                     profile_kind: str, label: str) -> int:
    profile = _profile(db, company_id, profile_kind)
    configured = explicit if explicit is not None else (getattr(profile, profile_attr, None) if profile else None)
    if not configured:
        raise HTTPException(409, f"{label} account is not configured; set it on the posting profile or pass it explicitly")
    account = db.get(Account, configured)
    if not account or account.company_id != company_id:
        raise HTTPException(404, f"{label} account was not found for company")
    return configured


def _has_link(db: Session, company_id: int, source_type: str, source_id: str,
              target_type: str = "journal_entry") -> bool:
    return db.scalar(
        select(DocumentLink.id).where(
            DocumentLink.company_id == company_id,
            DocumentLink.source_type == source_type,
            DocumentLink.source_id == str(source_id),
            DocumentLink.target_type == target_type,
        )
    ) is not None


def _link_document(db: Session, company_id: int, source_type: str, source_id: str,
                   target_type: str, target_id: str, relationship: str = "posts") -> None:
    if _has_link(db, company_id, source_type, source_id, target_type):
        return
    db.add(DocumentLink(company_id=company_id, source_type=source_type, source_id=str(source_id),
                        target_type=target_type, target_id=str(target_id), relationship=relationship))
    db.flush()


def _post_journal(db: Session, company_id: int, posting_date: date, reference: str, description: str,
                  debits: list[tuple[int, Decimal, str]], credit_lines: list[tuple[int, Decimal, str]],
                  *, source_type: str | None = None, source_id: str | None = None,
                  reversal_of_id: int | None = None, actor: str = "system") -> JournalEntry:
    total_debit = sum((_money(amount) for _, amount, _ in debits), ZERO)
    total_credit = sum((_money(amount) for _, amount, _ in credit_lines), ZERO)
    if total_debit <= ZERO or abs(total_debit - total_credit) > Decimal("0.01"):
        raise HTTPException(400, "Generated journal must be balanced and non-zero")
    _require_open_period(db, company_id, posting_date)
    account_ids = [account_id for account_id, _, _ in debits + credit_lines]
    validate_account_ids(db, company_id, account_ids)
    entry = JournalEntry(company_id=company_id, reference=reference[:60], description=description[:240],
                         posting_date=posting_date, status="posted", posted_at=utcnow(),
                         source_type=source_type, source_id=str(source_id) if source_id is not None else None,
                         reversal_of_id=reversal_of_id)
    for account_id, amount, memo in debits:
        entry.lines.append(JournalLine(account_id=account_id, debit=_money(amount), credit=ZERO, memo=memo[:240]))
    for account_id, amount, memo in credit_lines:
        entry.lines.append(JournalLine(account_id=account_id, debit=ZERO, credit=_money(amount), memo=memo[:240]))
    entry.assert_balanced()
    db.add(entry)
    db.flush()
    _audit(db, "auto_post", source_type or "journal_entry", entry.id, reference, actor=actor, company_id=company_id)
    return entry


def _post_source_journal(db: Session, company_id: int, posting_date: date, reference: str, description: str,
                         debits: list[tuple[int, Decimal, str]], credit_lines: list[tuple[int, Decimal, str]],
                         *, source_type: str, source_id: str, relationship: str = "posts",
                         reversal_of_id: int | None = None, actor: str = "system") -> JournalEntry | None:
    """Post a generated journal and its link atomically.

    The unique index on ``journal_entries(company_id, source_type, source_id)``
    is the final guard against concurrent double-posting; a losing caller gets
    ``None`` instead of a second journal.
    """
    try:
        with db.begin_nested():
            entry = _post_journal(db, company_id, posting_date, reference, description, debits, credit_lines,
                                  source_type=source_type, source_id=source_id,
                                  reversal_of_id=reversal_of_id, actor=actor)
            _link_document(db, company_id, source_type, source_id, "journal_entry", str(entry.id), relationship)
    except IntegrityError:
        return None
    return entry


def _reverse_journal(db: Session, entry_id: int, principal: dict, reversal_date: date) -> JournalEntry:
    entry = entity_for_company(db, JournalEntry, entry_id, principal, "Journal entry")
    if entry.status == "reversed":
        raise HTTPException(409, "Journal entry is already reversed")
    if entry.reversal_of_id:
        raise HTTPException(409, "A reversal entry cannot itself be reversed")
    debits = [(line.account_id, line.credit, f"Reversal of {entry.reference}: {line.memo}")
              for line in entry.lines if _money(line.credit) > ZERO]
    credit_lines = [(line.account_id, line.debit, f"Reversal of {entry.reference}: {line.memo}")
               for line in entry.lines if _money(line.debit) > ZERO]
    reversal = _post_source_journal(db, entry.company_id, reversal_date, f"REV-{entry.reference[:45]}",
                                    f"Reversal of journal {entry.id}", debits, credit_lines,
                                    source_type="reversal", source_id=str(entry.id),
                                    reversal_of_id=entry.id, actor=str(principal["sub"]))
    if reversal is None:
        raise HTTPException(409, "Journal entry is already reversed")
    entry.status = "reversed"
    return reversal


def _rate_for(db: Session, company_id: int, from_currency: str, to_currency: str,
              as_of: date) -> Decimal | None:
    row = db.scalar(
        select(ExchangeRate.rate).where(
            ExchangeRate.company_id == company_id,
            ExchangeRate.from_currency == from_currency,
            ExchangeRate.to_currency == to_currency,
            ExchangeRate.effective_date <= as_of,
        ).order_by(ExchangeRate.effective_date.desc())
    )
    return Decimal(row) if row is not None else None


def _currency_view(obj: Currency) -> dict:
    return {"id": obj.id, "code": obj.code, "name": obj.name, "symbol": obj.symbol,
            "decimal_places": obj.decimal_places, "active": obj.active}


def _rate_view(obj: ExchangeRate) -> dict:
    return {"id": obj.id, "from_currency": obj.from_currency, "to_currency": obj.to_currency,
            "rate": str(obj.rate), "effective_date": obj.effective_date, "source": obj.source}


def _budget_view(obj: Budget) -> dict:
    return {"id": obj.id, "name": obj.name, "account_id": obj.account_id,
            "cost_center": obj.cost_center, "period_start": obj.period_start,
            "period_end": obj.period_end, "amount": str(obj.amount),
            "alert_threshold": obj.alert_threshold, "status": obj.status}


def _line_view(obj: BankStatementLine) -> dict:
    return {"id": obj.id, "bank_account_id": obj.bank_account_id,
            "reconciliation_id": obj.reconciliation_id, "statement_date": obj.statement_date,
            "description": obj.description, "reference": obj.reference, "amount": str(obj.amount),
            "direction": obj.direction, "currency": obj.currency, "status": obj.status,
            "matched_journal_id": obj.matched_journal_id, "confidence": obj.confidence}


def _note_view(obj: CreditDebitNote) -> dict:
    return {"id": obj.id, "number": obj.number, "note_type": obj.note_type,
            "source_invoice_id": obj.source_invoice_id, "note_date": obj.note_date,
            "amount": str(obj.amount), "reason": obj.reason, "status": obj.status,
            "journal_entry_id": obj.journal_entry_id, "reversal_journal_id": obj.reversal_journal_id}


# ---------------------------------------------------------------------------
# Currency master and exchange rates
# ---------------------------------------------------------------------------
@router.post("/currencies")
def create_currency(data: CurrencyIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("finance:post"))):
    require_company_access(principal, data.company_id)
    code = data.code.upper()
    if db.scalar(select(Currency.id).where(Currency.company_id == data.company_id, Currency.code == code)):
        raise HTTPException(409, f"Currency {code} already exists")
    obj = Currency(company_id=data.company_id, code=code, name=data.name.strip(),
                   symbol=data.symbol, decimal_places=data.decimal_places)
    db.add(obj); db.flush(); _audit(db, "create", "currency", obj.id, code, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return _currency_view(obj)


@router.get("/currencies")
def list_currencies(company_id: int, db: Session = Depends(get_db),
                    principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(Currency).where(Currency.company_id == company_id).order_by(Currency.code)).all()
    return [_currency_view(row) for row in rows]


@router.post("/exchange-rates")
def create_exchange_rate(data: ExchangeRateIn, db: Session = Depends(get_db),
                         principal=Depends(require_permission("finance:post"))):
    require_company_access(principal, data.company_id)
    if data.from_currency == data.to_currency:
        raise HTTPException(400, "Source and target currencies must differ")
    from_code, to_code = data.from_currency.upper(), data.to_currency.upper()
    existing = db.scalar(select(ExchangeRate).where(
        ExchangeRate.company_id == data.company_id, ExchangeRate.from_currency == from_code,
        ExchangeRate.to_currency == to_code, ExchangeRate.effective_date == data.effective_date))
    if existing:
        existing.rate = data.rate; existing.source = data.source
        db.commit(); db.refresh(existing)
        return _rate_view(existing)
    obj = ExchangeRate(company_id=data.company_id, from_currency=from_code, to_currency=to_code,
                       rate=data.rate, effective_date=data.effective_date, source=data.source)
    db.add(obj); db.flush(); _audit(db, "create", "exchange_rate", obj.id, f"{from_code}/{to_code}", actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return _rate_view(obj)


@router.get("/exchange-rates")
def list_exchange_rates(company_id: int, from_currency: str | None = None,
                        to_currency: str | None = None, as_of: date | None = None,
                        db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(ExchangeRate).where(ExchangeRate.company_id == company_id)
    if from_currency:
        q = q.where(ExchangeRate.from_currency == from_currency.upper())
    if to_currency:
        q = q.where(ExchangeRate.to_currency == to_currency.upper())
    if as_of:
        q = q.where(ExchangeRate.effective_date <= as_of)
    rows = db.scalars(q.order_by(ExchangeRate.effective_date.desc(), ExchangeRate.id.desc())).all()
    return [_rate_view(row) for row in rows]


@router.post("/fx-revalue")
def revalue_foreign_currency(data: RevalueIn, db: Session = Depends(get_db),
                             principal=Depends(require_permission("finance:post"))):
    require_company_access(principal, data.company_id)
    company = db.get(Company, data.company_id)
    if not company:
        raise HTTPException(404, "Company not found")
    base = (data.base_currency or company.base_currency).upper()
    _require_open_period(db, data.company_id, data.as_of)
    gain_id = _resolve_account(db, data.company_id, data.fx_gain_account_id, "fx_gain_account_id", "sales", "FX gain")
    loss_id = _resolve_account(db, data.company_id, data.fx_loss_account_id, "fx_loss_account_id", "sales", "FX loss")
    sales_profile = _profile(db, data.company_id, "sales")
    procurement_profile = _profile(db, data.company_id, "procurement")
    ar_id = sales_profile.receivable_account_id if sales_profile else None
    ap_id = procurement_profile.payable_account_id if procurement_profile else None
    if not ar_id or not ap_id:
        raise HTTPException(409, "Receivable and payable accounts must be configured before FX revaluation")
    validate_account_ids(db, data.company_id, [ar_id, ap_id, gain_id, loss_id])

    invoices = db.scalars(select(Invoice).where(
        Invoice.company_id == data.company_id,
        Invoice.currency != base,
        Invoice.status.in_(["open", "partially_paid"]),
        Invoice.invoice_date <= data.as_of,
    )).all()
    posted, skipped = [], []
    for invoice in invoices:
        captured = _money(invoice.exchange_rate or 1)
        current = _rate_for(db, data.company_id, invoice.currency, base, data.as_of)
        if current is None:
            skipped.append({"invoice_id": invoice.id, "reason": "No exchange rate for as-of date"})
            continue
        delta = _money(_money(invoice.outstanding) * (current - captured))
        if abs(delta) < Decimal("0.01"):
            continue
        marker = f"{invoice.id}-{data.as_of.isoformat()}"
        if _has_link(db, data.company_id, "fx_revaluation", marker):
            continue
        if invoice.invoice_type == "ar":
            if delta > 0:
                debits, credit_lines = [(ar_id, delta, "FX revaluation gain")], [(gain_id, delta, "FX revaluation gain")]
            else:
                amount = -delta
                debits, credit_lines = [(loss_id, amount, "FX revaluation loss")], [(ar_id, amount, "FX revaluation loss")]
        else:
            if delta > 0:
                debits, credit_lines = [(loss_id, delta, "FX revaluation loss")], [(ap_id, delta, "FX revaluation loss")]
            else:
                amount = -delta
                debits, credit_lines = [(ap_id, amount, "FX revaluation gain")], [(gain_id, amount, "FX revaluation gain")]
        entry = _post_source_journal(db, data.company_id, data.as_of, f"FX-{invoice.number[:45]}",
                                     f"FX revaluation of {invoice.number}", debits, credit_lines,
                                     source_type="fx_revaluation", source_id=marker,
                                     relationship="revalues", actor=str(principal["sub"]))
        if entry is None:
            continue
        posted.append({"invoice_id": invoice.id, "journal_entry_id": entry.id, "adjustment": str(delta)})
    db.commit()
    return {"company_id": data.company_id, "as_of": data.as_of, "base_currency": base,
            "posted": posted, "skipped": skipped}


# ---------------------------------------------------------------------------
# Budgets and variance
# ---------------------------------------------------------------------------
@router.post("/budgets")
def create_budget(data: BudgetIn, db: Session = Depends(get_db),
                  principal=Depends(require_permission("finance:post"))):
    require_company_access(principal, data.company_id)
    if data.period_end < data.period_start:
        raise HTTPException(400, "Budget period end cannot precede start")
    account = db.get(Account, data.account_id)
    if not account or account.company_id != data.company_id:
        raise HTTPException(404, "Budget account was not found for company")
    obj = Budget(company_id=data.company_id, name=data.name.strip(), account_id=data.account_id,
                 cost_center=data.cost_center, period_start=data.period_start, period_end=data.period_end,
                 amount=data.amount, alert_threshold=data.alert_threshold)
    db.add(obj); db.flush(); _audit(db, "create", "budget", obj.id, obj.name, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return _budget_view(obj)


@router.get("/budgets")
def list_budgets(company_id: int, db: Session = Depends(get_db),
                 principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(Budget).where(Budget.company_id == company_id).order_by(Budget.period_start)).all()
    return [_budget_view(row) for row in rows]


@router.get("/budgets/variance")
def budget_variance(company_id: int, budget_id: int | None = None,
                    db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Budget).where(Budget.company_id == company_id)
    if budget_id:
        q = q.where(Budget.id == budget_id)
    budgets = db.scalars(q.order_by(Budget.period_start)).all()
    result = []
    for budget in budgets:
        rows = db.execute(
            select(JournalLine.debit, JournalLine.credit).join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalLine.account_id == budget.account_id, JournalEntry.company_id == company_id,
                   JournalEntry.status.in_(POSTED_STATUSES), JournalEntry.posting_date.between(budget.period_start, budget.period_end))
        ).all()
        # Net first, then take the magnitude, so a reversal cancels its original
        # instead of being counted as a second movement.
        actual = abs(_money(sum((_money(Decimal(debit) - Decimal(credit)) for debit, credit in rows), ZERO)))
        amount = _money(budget.amount)
        utilisation = (actual / amount * 100).quantize(Decimal("0.01")) if amount > ZERO else ZERO
        variance = _money(amount - actual)
        result.append({**_budget_view(budget), "actual": str(actual), "variance": str(variance),
                       "utilisation_percent": str(utilisation),
                       "alert": utilisation >= Decimal(budget.alert_threshold)})
    return result


# ---------------------------------------------------------------------------
# Bank reconciliation workbench
# ---------------------------------------------------------------------------
@router.post("/bank-statement-lines")
def create_statement_line(data: StatementLineIn, db: Session = Depends(get_db),
                          principal=Depends(require_permission("finance:post"))):
    require_company_access(principal, data.company_id)
    bank = db.get(BankAccount, data.bank_account_id)
    if not bank or bank.company_id != data.company_id:
        raise HTTPException(404, "Bank account was not found for company")
    recon_id = data.reconciliation_id
    if recon_id is not None:
        recon = db.get(BankReconciliation, recon_id)
        if not recon or recon.company_id != data.company_id or recon.bank_account_id != bank.id:
            raise HTTPException(404, "Reconciliation was not found for this bank account")
    obj = BankStatementLine(company_id=data.company_id, bank_account_id=bank.id, reconciliation_id=recon_id,
                            statement_date=data.statement_date, description=data.description.strip(),
                            reference=data.reference, amount=data.amount, direction=data.direction,
                            currency=data.currency.upper())
    db.add(obj); db.flush(); _audit(db, "import", "bank_statement_line", obj.id, obj.description, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return _line_view(obj)


@router.get("/bank-statement-lines")
def list_statement_lines(company_id: int, reconciliation_id: int | None = None,
                         status: str | None = None, db: Session = Depends(get_db),
                         principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(BankStatementLine).where(BankStatementLine.company_id == company_id)
    if reconciliation_id:
        q = q.where(BankStatementLine.reconciliation_id == reconciliation_id)
    if status:
        q = q.where(BankStatementLine.status == status)
    rows = db.scalars(q.order_by(BankStatementLine.statement_date.desc(), BankStatementLine.id.desc())).all()
    return [_line_view(row) for row in rows]


def _reconciliation_summary(db: Session, recon: BankReconciliation) -> dict:
    lines = db.scalars(select(BankStatementLine).where(
        BankStatementLine.company_id == recon.company_id, BankStatementLine.reconciliation_id == recon.id)).all()
    matched = [line for line in lines if line.status == "matched"]
    unmatched = [line for line in lines if line.status != "matched"]
    def signed(line):
        return _money(line.amount) * (1 if line.direction == "credit" else -1)
    statement_movement = sum((signed(line) for line in lines), ZERO)
    expected = _money(Decimal(recon.closing_balance) - Decimal(recon.opening_balance))
    ageing = {"0-7": 0, "8-30": 0, "31-60": 0, "60+": 0}
    for line in unmatched:
        days = (recon.statement_date - line.statement_date).days
        key = "0-7" if days <= 7 else "8-30" if days <= 30 else "31-60" if days <= 60 else "60+"
        ageing[key] += 1
    return {"id": recon.id, "bank_account_id": recon.bank_account_id,
            "statement_date": recon.statement_date, "status": recon.status,
            "opening_balance": str(recon.opening_balance), "closing_balance": str(recon.closing_balance),
            "line_count": len(lines), "matched_count": len(matched), "unmatched_count": len(unmatched),
            "matched_amount": str(sum((signed(line) for line in matched), ZERO)),
            "unmatched_amount": str(sum((signed(line) for line in unmatched), ZERO)),
            "statement_movement": str(statement_movement), "expected_movement": str(expected),
            "variance": str(_money(expected - statement_movement)), "ageing": ageing}


@router.post("/bank-reconciliations/{recon_id}/auto-match")
def auto_match_bank(recon_id: int, data: AutoMatchIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("finance:post"))):
    recon = entity_for_company(db, BankReconciliation, recon_id, principal, "Bank reconciliation")
    bank = db.get(BankAccount, recon.bank_account_id)
    if not bank or bank.company_id != recon.company_id:
        raise HTTPException(404, "Bank account was not found for company")
    bank_gl = bank.gl_account_id
    if not bank_gl:
        raise HTTPException(409, "Bank account has no GL account; set gl_account_id first")
    validate_account_ids(db, recon.company_id, [bank_gl])

    lines = db.scalars(select(BankStatementLine).where(
        BankStatementLine.company_id == recon.company_id,
        BankStatementLine.reconciliation_id == recon.id,
        BankStatementLine.status == "unmatched").order_by(BankStatementLine.statement_date)).all()
    start = recon.statement_date - timedelta(days=data.tolerance_days)
    end = recon.statement_date + timedelta(days=data.tolerance_days)
    candidates = db.execute(
        select(JournalEntry, JournalLine).join(JournalLine, JournalLine.entry_id == JournalEntry.id)
        .where(JournalEntry.company_id == recon.company_id, JournalEntry.status.in_(POSTED_STATUSES),
               JournalLine.account_id == bank_gl, JournalEntry.posting_date.between(start, end))
    ).all()
    used_line_ids: set[int] = set()
    matched = 0
    for line in lines:
        signed = _money(line.amount) if line.direction == "credit" else -_money(line.amount)
        best = None
        for entry, journal_line in candidates:
            if journal_line.id in used_line_ids:
                continue
            movement = _money(Decimal(journal_line.debit) - Decimal(journal_line.credit))
            if abs(movement - signed) > Decimal("0.01"):
                continue
            score = 10
            if abs((entry.posting_date - line.statement_date).days) <= 1:
                score += 20
            reference = (line.reference or "").lower()
            if reference and (reference in entry.reference.lower() or reference in (journal_line.memo or "").lower()):
                score += 70
            if best is None or score > best[0]:
                best = (score, entry, journal_line)
        if best:
            score, entry, journal_line = best
            line.status = "matched"
            line.matched_journal_id = entry.id
            line.matched_at = utcnow()
            line.confidence = score
            used_line_ids.add(journal_line.id)
            matched += 1

    remaining = [line for line in lines if line.status == "unmatched"]
    if data.auto_post_unmatched and remaining:
        clearing_id = _resolve_account(db, recon.company_id, data.clearing_account_id,
                                       "clearing_account_id", "sales", "Bank clearing")
        validate_account_ids(db, recon.company_id, [clearing_id])
        for line in remaining:
            amount = _money(line.amount)
            if line.direction == "credit":
                debits, credit_lines = [(bank_gl, amount, line.description)], [(clearing_id, amount, line.description)]
            else:
                debits, credit_lines = [(clearing_id, amount, line.description)], [(bank_gl, amount, line.description)]
            entry = _post_source_journal(db, recon.company_id, line.statement_date,
                                         f"BST-{line.id}", f"Bank statement: {line.description}",
                                         debits, credit_lines, source_type="bank_statement", source_id=str(line.id), actor=str(principal["sub"]))
            if entry is None:
                continue
            line.matched_journal_id = entry.id
            line.status = "clearing"
            line.matched_at = utcnow()
            line.confidence = 0
    recon.status = "reconciled" if all(line.status == "matched" for line in lines) else "in_review"
    _audit(db, "auto_match", "bank_reconciliation", recon.id, f"matched={matched}; auto_posted={len(remaining) if data.auto_post_unmatched else 0}", actor=str(principal["sub"]), company_id=recon.company_id)
    db.commit()
    return {"reconciliation_id": recon.id, "matched": matched, "auto_posted": len(remaining) if data.auto_post_unmatched else 0,
            **_reconciliation_summary(db, recon)}


@router.get("/bank-reconciliations/{recon_id}/summary")
def bank_reconciliation_summary(recon_id: int, db: Session = Depends(get_db),
                                principal=Depends(require_permission("data:view"))):
    recon = entity_for_company(db, BankReconciliation, recon_id, principal, "Bank reconciliation")
    return _reconciliation_summary(db, recon)


# ---------------------------------------------------------------------------
# Credit/debit notes, reversals and subledger-to-GL automation
# ---------------------------------------------------------------------------
@router.post("/credit-debit-notes")
def create_note(data: NoteIn, db: Session = Depends(get_db),
                principal=Depends(require_permission("finance:post"))):
    require_company_access(principal, data.company_id)
    if data.source_invoice_id is not None:
        invoice = db.get(Invoice, data.source_invoice_id)
        if not invoice or invoice.company_id != data.company_id:
            raise HTTPException(404, "Source invoice was not found for company")
    number = data.number or f"{'CN' if data.note_type == 'credit' else 'DN'}-{uuid.uuid4().hex[:8].upper()}"
    if db.scalar(select(CreditDebitNote.id).where(CreditDebitNote.company_id == data.company_id,
                                                  CreditDebitNote.number == number)):
        raise HTTPException(409, f"Note number {number} already exists")
    obj = CreditDebitNote(company_id=data.company_id, source_invoice_id=data.source_invoice_id,
                          note_type=data.note_type, number=number, note_date=data.note_date,
                          amount=data.amount, reason=data.reason)
    db.add(obj); db.flush(); _audit(db, "create", "credit_debit_note", obj.id, number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return _note_view(obj)


@router.get("/credit-debit-notes")
def list_notes(company_id: int, db: Session = Depends(get_db),
               principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(CreditDebitNote).where(CreditDebitNote.company_id == company_id)
                      .order_by(CreditDebitNote.note_date.desc())).all()
    return [_note_view(row) for row in rows]


@router.post("/credit-debit-notes/{note_id}/post")
def post_note(note_id: int, data: NotePostIn, db: Session = Depends(get_db),
              principal=Depends(require_permission("finance:post"))):
    note = entity_for_company(db, CreditDebitNote, note_id, principal, "Credit/debit note")
    if note.status != "draft":
        raise HTTPException(409, "Only draft notes can be posted")
    ar_id = _resolve_account(db, note.company_id, data.ar_account_id, "receivable_account_id", "sales", "Receivable")
    revenue_id = _resolve_account(db, note.company_id, data.revenue_account_id,
                                  "sales_returns_account_id" if note.note_type == "credit" else "revenue_account_id",
                                  "sales", "Sales returns" if note.note_type == "credit" else "Revenue")
    amount = _money(note.amount)
    if note.note_type == "credit":
        debits, credit_lines = [(revenue_id, amount, f"Credit note {note.number}")], [(ar_id, amount, f"Credit note {note.number}")]
    else:
        debits, credit_lines = [(ar_id, amount, f"Debit note {note.number}")], [(revenue_id, amount, f"Debit note {note.number}")]
    entry = _post_source_journal(db, note.company_id, note.note_date, f"CN-{note.number[:50]}",
                                 note.reason or note.number, debits, credit_lines,
                                 source_type=f"{note.note_type}_note", source_id=str(note.id), actor=str(principal["sub"]))
    if entry is None:
        raise HTTPException(409, "Note is already posted")
    note.status = "posted"
    note.journal_entry_id = entry.id
    _audit(db, "post", "credit_debit_note", note.id, note.number, actor=str(principal["sub"]), company_id=note.company_id)
    db.commit()
    return {**_note_view(note), "journal_entry_id": entry.id}


@router.post("/credit-debit-notes/{note_id}/reverse")
def reverse_note(note_id: int, data: ReverseIn, db: Session = Depends(get_db),
                 principal=Depends(require_permission("finance:post"))):
    note = entity_for_company(db, CreditDebitNote, note_id, principal, "Credit/debit note")
    if note.status != "posted" or not note.journal_entry_id:
        raise HTTPException(409, "Only a posted note can be reversed")
    reversal = _reverse_journal(db, note.journal_entry_id, principal, data.reversal_date)
    note.status = "reversed"
    note.reversal_journal_id = reversal.id
    note.reversed_at = utcnow()
    _audit(db, "reverse", "credit_debit_note", note.id, note.number, actor=str(principal["sub"]), company_id=note.company_id)
    db.commit()
    return {**_note_view(note), "reversal_journal_id": reversal.id}


@router.post("/journals/{entry_id}/reverse")
def reverse_journal(entry_id: int, data: ReverseIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("finance:post"))):
    reversal = _reverse_journal(db, entry_id, principal, data.reversal_date)
    db.commit()
    return {"id": reversal.id, "status": reversal.status, "reversal_of_id": reversal.reversal_of_id}


@router.post("/invoices/{invoice_id}/reverse")
def reverse_invoice(invoice_id: int, data: ReverseIn, db: Session = Depends(get_db),
                    principal=Depends(require_permission("finance:post"))):
    invoice = entity_for_company(db, Invoice, invoice_id, principal, "Invoice")
    link = db.scalar(select(DocumentLink).where(
        DocumentLink.company_id == invoice.company_id, DocumentLink.source_type == "invoice",
        DocumentLink.source_id == str(invoice.id), DocumentLink.target_type == "journal_entry"))
    if not link:
        raise HTTPException(409, "Invoice has no posted GL entry to reverse; run subledger sync first")
    reversal = _reverse_journal(db, int(link.target_id), principal, data.reversal_date)
    invoice.status = "void"
    _audit(db, "reverse", "invoice", invoice.id, invoice.number, actor=str(principal["sub"]), company_id=invoice.company_id)
    db.commit()
    return {"invoice_id": invoice.id, "invoice_status": invoice.status, "reversal_journal_id": reversal.id}


def post_invoice_gl(db: Session, invoice: Invoice, actor: str = "system") -> JournalEntry | None:
    """Post an invoice's GL journal using the company posting profiles.

    This is the single mapping used both by subledger sync and by atomic
    invoice posting (Phase 2B): AR Dr receivable / Cr revenue, AP Dr
    expense-or-inventory / Cr payable, always at ``base_amount``. Raises
    HTTPException(409) when profiles/accounts are missing or the amount is
    zero, so callers can fail the whole transaction atomically. Returns
    None when a concurrent poster already created the journal.
    """
    sales_profile = _profile(db, invoice.company_id, "sales")
    procurement_profile = _profile(db, invoice.company_id, "procurement")
    if not sales_profile or not procurement_profile:
        raise HTTPException(409, "Sales and procurement posting profiles must be configured")
    amount = _money(invoice.base_amount)
    if amount <= ZERO:
        raise HTTPException(409, "Zero-amount invoice cannot post to GL")
    if invoice.invoice_type == "ar":
        ar_id, other_id = sales_profile.receivable_account_id, sales_profile.revenue_account_id
        label = "Revenue"
        debits, credit_lines = [(ar_id, amount, invoice.number)], [(other_id, amount, invoice.number)]
    else:
        ar_id = procurement_profile.payable_account_id
        other_id = procurement_profile.expense_account_id or procurement_profile.inventory_account_id
        label = "Expense"
        debits, credit_lines = [(other_id, amount, invoice.number)], [(ar_id, amount, invoice.number)]
    if not ar_id or not other_id:
        raise HTTPException(409, "Posting accounts not configured")
    return _post_source_journal(db, invoice.company_id, invoice.invoice_date,
                                f"INV-{invoice.number[:48]}",
                                f"{label} from invoice {invoice.number}", debits, credit_lines,
                                source_type="invoice", source_id=str(invoice.id), actor=actor)


def post_payment_gl(db: Session, payment: Payment, actor: str = "system") -> JournalEntry | None:
    """Post a payment's GL journal (same mapping as subledger sync).

    Receipt: Dr bank GL (bank account's GL or procurement clearing) / Cr
    receivable. Supplier payment: Dr payable / Cr bank GL. Raises
    HTTPException(409) when accounts are missing or the amount is zero.
    Returns None when a concurrent poster already created the journal.
    """
    sales_profile = _profile(db, payment.company_id, "sales")
    procurement_profile = _profile(db, payment.company_id, "procurement")
    if not sales_profile or not procurement_profile:
        raise HTTPException(409, "Sales and procurement posting profiles must be configured")
    amount = _money(payment.base_amount)
    if amount <= ZERO:
        raise HTTPException(409, "Zero-amount payment cannot post to GL")
    bank = db.get(BankAccount, payment.bank_account_id) if payment.bank_account_id else None
    bank_gl = bank.gl_account_id if bank and bank.company_id == payment.company_id else None
    bank_gl = bank_gl or procurement_profile.clearing_account_id
    if not bank_gl:
        raise HTTPException(409, "Bank GL / clearing account not configured")
    if payment.payment_type == "receipt":
        ar_id = sales_profile.receivable_account_id
        if not ar_id:
            raise HTTPException(409, "Receivable account not configured")
        # TCS: collect on receipts the same way TDS is withheld on payments.
        debits = [(bank_gl, amount, payment.reference)]
        credit_lines = [(ar_id, amount, payment.reference)]
        withheld = Decimal(getattr(payment, "tds_amount", 0) or 0)
        if withheld > 0:
            withheld_id = procurement_profile.tax_withheld_account_id
            if not withheld_id:
                raise HTTPException(409, "Tax withheld account is not configured on the procurement posting profile")
            if withheld >= amount:
                raise HTTPException(409, "Tax withheld amount must be less than the receipt amount")
            debits = [(bank_gl, amount - withheld, payment.reference),
                      (withheld_id, withheld, payment.reference)]
    else:
        ap_id = procurement_profile.payable_account_id
        if not ap_id:
            raise HTTPException(409, "Payable account not configured")
        debits = [(ap_id, amount, payment.reference)]
        credit_lines = [(bank_gl, amount, payment.reference)]
        withheld = Decimal(getattr(payment, "tds_amount", 0) or 0)
        if withheld > 0:
            withheld_id = procurement_profile.tax_withheld_account_id
            if not withheld_id:
                raise HTTPException(409, "Tax withheld account is not configured on the procurement posting profile")
            if withheld >= amount:
                raise HTTPException(409, "Tax withheld amount must be less than the payment amount")
            credit_lines = [(bank_gl, amount - withheld, payment.reference),
                       (withheld_id, withheld, payment.reference)]
    return _post_source_journal(db, payment.company_id, payment.payment_date,
                                f"PAY-{payment.reference[:48]}",
                                f"Bank movement: {payment.reference}", debits, credit_lines,
                                source_type="payment", source_id=str(payment.id), actor=actor)


@router.post("/subledger/sync")
def sync_subledger(data: SyncIn, db: Session = Depends(get_db),
                   principal=Depends(require_permission("finance:post"))):
    require_company_access(principal, data.company_id)
    as_of = data.as_of or business_date()
    posted, skipped = [], []
    sales_profile = _profile(db, data.company_id, "sales")
    procurement_profile = _profile(db, data.company_id, "procurement")
    if not sales_profile or not procurement_profile:
        raise HTTPException(409, "Sales and procurement posting profiles must be configured")

    if data.include_invoices:
        invoices = db.scalars(select(Invoice).where(
            Invoice.company_id == data.company_id,
            Invoice.status.in_(["open", "partially_paid", "paid"]),
            Invoice.invoice_date <= as_of).order_by(Invoice.invoice_date)).all()
        for invoice in invoices:
            if _has_link(db, data.company_id, "invoice", invoice.id):
                continue
            amount = _money(invoice.base_amount)
            try:
                entry = post_invoice_gl(db, invoice, actor=str(principal["sub"]))
            except HTTPException as exc:
                skipped.append({"source": "invoice", "id": invoice.id, "reason": str(exc.detail)})
                continue
            if entry is None:
                skipped.append({"source": "invoice", "id": invoice.id, "reason": "Already posted"})
                continue
            posted.append({"source": "invoice", "id": invoice.id, "journal_entry_id": entry.id, "amount": str(amount)})

    if data.include_payments:
        payments = db.scalars(select(Payment).where(
            Payment.company_id == data.company_id, Payment.payment_date <= as_of).order_by(Payment.payment_date)).all()
        for payment in payments:
            if _has_link(db, data.company_id, "payment", payment.id):
                continue
            amount = _money(payment.base_amount)
            try:
                entry = post_payment_gl(db, payment, actor=str(principal["sub"]))
            except HTTPException as exc:
                skipped.append({"source": "payment", "id": payment.id, "reason": str(exc.detail)})
                continue
            if entry is None:
                skipped.append({"source": "payment", "id": payment.id, "reason": "Already posted"})
                continue
            posted.append({"source": "payment", "id": payment.id, "journal_entry_id": entry.id, "amount": str(amount)})

    if data.include_grns:
        receipts = db.scalars(select(GoodsReceipt).where(
            GoodsReceipt.company_id == data.company_id, GoodsReceipt.status == "posted",
            GoodsReceipt.receipt_date <= as_of).options(selectinload(GoodsReceipt.lines))).all()
        po_line_ids = [line.purchase_order_line_id for receipt in receipts for line in receipt.lines]
        po_lines = {row.id: row for row in db.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.id.in_(po_line_ids))).all()} if po_line_ids else {}
        for receipt in receipts:
            if _has_link(db, data.company_id, "goods_receipt", receipt.id):
                continue
            amount = sum((_money(Decimal(line.quantity)
                                 * Decimal(po_lines[line.purchase_order_line_id].unit_price))
                          for line in receipt.lines if line.purchase_order_line_id in po_lines), ZERO)
            if amount <= ZERO:
                skipped.append({"source": "goods_receipt", "id": receipt.id, "reason": "No priced receipt lines"})
                continue
            inventory_id = procurement_profile.inventory_account_id
            ap_id = procurement_profile.payable_account_id
            if not inventory_id or not ap_id:
                skipped.append({"source": "goods_receipt", "id": receipt.id, "reason": "Inventory/AP accounts not configured"})
                continue
            try:
                entry = _post_source_journal(db, data.company_id, receipt.receipt_date,
                                             f"GRN-{receipt.number[:48]}",
                                             f"Inventory receipt {receipt.number}",
                                             [(inventory_id, amount, receipt.number)],
                                             [(ap_id, amount, receipt.number)],
                                             source_type="goods_receipt", source_id=str(receipt.id), actor=str(principal["sub"]))
            except HTTPException as exc:
                skipped.append({"source": "goods_receipt", "id": receipt.id, "reason": str(exc.detail)})
                continue
            if entry is None:
                skipped.append({"source": "goods_receipt", "id": receipt.id, "reason": "Already posted"})
                continue
            posted.append({"source": "goods_receipt", "id": receipt.id, "journal_entry_id": entry.id, "amount": str(amount)})
    db.commit()
    return {"company_id": data.company_id, "as_of": as_of, "posted": posted, "skipped": skipped,
            "posted_count": len(posted), "skipped_count": len(skipped)}


# ---------------------------------------------------------------------------
# Fixed assets with GL linkage
# ---------------------------------------------------------------------------
@router.patch("/fixed-assets/{asset_id}")
def update_fixed_asset_gl(asset_id: int, data: AssetGlIn, db: Session = Depends(get_db),
                          principal=Depends(require_permission("finance:post"))):
    asset = entity_for_company(db, FixedAsset, asset_id, principal, "Fixed asset")
    payload = data.model_dump(exclude_unset=True)
    for key, value in payload.items():
        if key.endswith("account_id") and value is not None:
            account = db.get(Account, value)
            if not account or account.company_id != asset.company_id:
                raise HTTPException(404, f"{key} was not found for company")
        setattr(asset, key, value)
    db.commit(); db.refresh(asset)
    return {"id": asset.id, "asset_account_id": asset.asset_account_id,
            "accumulated_depreciation_account_id": asset.accumulated_depreciation_account_id,
            "depreciation_expense_account_id": asset.depreciation_expense_account_id,
            "impairment_loss": str(asset.impairment_loss)}


@router.post("/fixed-assets/{asset_id}/capitalize")
def capitalize_asset(asset_id: int, data: CapitalizeIn, db: Session = Depends(get_db),
                     principal=Depends(require_permission("finance:post"))):
    asset = entity_for_company(db, FixedAsset, asset_id, principal, "Fixed asset")
    if asset.status != "active" or _has_link(db, asset.company_id, "asset_capitalisation", asset.id):
        raise HTTPException(409, "Asset is not active or is already capitalised")
    asset_id_account = _resolve_account(db, asset.company_id, data.asset_account_id or asset.asset_account_id,
                                        "asset_account_id", "sales", "Fixed asset")
    payable_id = _resolve_account(db, asset.company_id, data.payable_account_id, "payable_account_id", "procurement", "Payable")
    amount = _money(asset.cost)
    entry = _post_source_journal(db, asset.company_id, asset.purchase_date, f"FA-{asset.code[:48]}",
                                 f"Capitalisation of {asset.name}",
                                 [(asset_id_account, amount, asset.name)], [(payable_id, amount, asset.name)],
                                 source_type="asset_capitalisation", source_id=str(asset.id), actor=str(principal["sub"]))
    if entry is None:
        raise HTTPException(409, "Asset is already capitalised")
    db.commit()
    return {"asset_id": asset.id, "journal_entry_id": entry.id, "amount": str(amount)}


@router.post("/fixed-assets/{asset_id}/depreciate")
def post_asset_depreciation(asset_id: int, data: DepreciateIn, db: Session = Depends(get_db),
                            principal=Depends(require_permission("finance:post"))):
    asset = entity_for_company(db, FixedAsset, asset_id, principal, "Fixed asset")
    if asset.status != "active":
        raise HTTPException(409, "Asset is not active")
    marker = f"{asset.id}-{data.depreciation_date.isoformat()}-{data.months}"
    if _has_link(db, asset.company_id, "asset_depreciation", marker):
        raise HTTPException(409, "Depreciation for this asset and period is already posted")
    cap = _money(Decimal(asset.cost) - Decimal(asset.salvage_value) - Decimal(asset.impairment_loss or 0))
    life = max(int(asset.useful_life_months or 1), 1)
    monthly = (cap / Decimal(life)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    remaining = max(cap - _money(asset.accumulated_depreciation), ZERO)
    amount = min(_money(monthly * data.months), remaining)
    if amount <= ZERO:
        raise HTTPException(409, "Asset is fully depreciated")
    expense_id = _resolve_account(db, asset.company_id, data.expense_account_id or asset.depreciation_expense_account_id,
                                  "depreciation_expense_account_id", "sales", "Depreciation expense")
    accum_id = _resolve_account(db, asset.company_id, data.accumulated_account_id or asset.accumulated_depreciation_account_id,
                                "accumulated_depreciation_account_id", "sales", "Accumulated depreciation")
    entry = _post_source_journal(db, asset.company_id, data.depreciation_date, f"DEP-{asset.code[:48]}",
                                 f"Depreciation for {asset.name} ({data.months} month(s))",
                                 [(expense_id, amount, asset.name)], [(accum_id, amount, asset.name)],
                                 source_type="asset_depreciation", source_id=marker, actor=str(principal["sub"]))
    if entry is None:
        raise HTTPException(409, "Depreciation for this asset and period is already posted")
    asset.accumulated_depreciation = _money(Decimal(asset.accumulated_depreciation) + amount)
    db.commit()
    return {"asset_id": asset.id, "journal_entry_id": entry.id, "amount": str(amount),
            "accumulated_depreciation": str(asset.accumulated_depreciation)}


@router.post("/fixed-assets/{asset_id}/dispose")
def dispose_asset(asset_id: int, data: DisposeIn, db: Session = Depends(get_db),
                  principal=Depends(require_permission("finance:post"))):
    asset = entity_for_company(db, FixedAsset, asset_id, principal, "Fixed asset")
    if asset.status != "active":
        raise HTTPException(409, "Asset is not active")
    if _has_link(db, asset.company_id, "asset_disposal", asset.id):
        raise HTTPException(409, "Asset is already disposed")
    asset_account = _resolve_account(db, asset.company_id, asset.asset_account_id, "asset_account_id", "sales", "Fixed asset")
    accum_account = _resolve_account(db, asset.company_id, asset.accumulated_depreciation_account_id,
                                     "accumulated_depreciation_account_id", "sales", "Accumulated depreciation")
    cost = max(_money(asset.cost) - _money(asset.impairment_loss or 0), ZERO)
    accum = min(_money(asset.accumulated_depreciation), cost)
    net = max(cost - accum, ZERO)
    proceeds = _money(data.proceeds)
    debits: list[tuple[int, Decimal, str]] = [(accum_account, accum, f"Disposal of {asset.name}")]
    credit_lines: list[tuple[int, Decimal, str]] = [(asset_account, cost, f"Disposal of {asset.name}")]
    if proceeds > ZERO:
        if data.bank_account_id:
            bank = db.get(BankAccount, data.bank_account_id)
            if not bank or bank.company_id != asset.company_id or not bank.gl_account_id:
                raise HTTPException(404, "Bank account with GL link was not found for company")
            debits.append((bank.gl_account_id, proceeds, "Disposal proceeds"))
        else:
            clearing = _resolve_account(db, asset.company_id, None, "clearing_account_id", "sales", "Bank clearing")
            debits.append((clearing, proceeds, "Disposal proceeds"))
    if proceeds > net:
        gain = _resolve_account(db, asset.company_id, data.gain_account_id, "fx_gain_account_id", "sales", "Disposal gain")
        credit_lines.append((gain, _money(proceeds - net), "Disposal gain"))
    elif net > proceeds:
        loss = _resolve_account(db, asset.company_id, data.loss_account_id, "fx_loss_account_id", "sales", "Disposal loss")
        debits.append((loss, _money(net - proceeds), "Disposal loss"))
    entry = _post_source_journal(db, asset.company_id, data.disposal_date, f"DIS-{asset.code[:48]}",
                                 f"Disposal of {asset.name}", debits, credit_lines,
                                 source_type="asset_disposal", source_id=str(asset.id), actor=str(principal["sub"]))
    if entry is None:
        raise HTTPException(409, "Asset is already disposed")
    asset.status = "disposed"
    asset.disposal_date = data.disposal_date
    asset.disposal_proceeds = proceeds
    asset.disposal_journal_id = entry.id
    db.commit()
    return {"asset_id": asset.id, "journal_entry_id": entry.id, "gain_loss": str(_money(proceeds - net))}


# ---------------------------------------------------------------------------
# Cash-flow statement
# ---------------------------------------------------------------------------
@router.get("/cash-flow")
def cash_flow(company_id: int, from_date: date | None = None, to_date: date | None = None,
              db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    direct_q = (select(JournalEntry.posting_date, JournalLine.debit, JournalLine.credit, JournalEntry.source_type)
                .select_from(JournalEntry)
                .join(JournalLine, JournalLine.entry_id == JournalEntry.id)
                .join(Account, Account.id == JournalLine.account_id)
                .where(JournalEntry.company_id == company_id, JournalEntry.status.in_(POSTED_STATUSES),
                       Account.company_id == company_id, Account.account_type.in_(["bank", "cash"])))
    if from_date:
        direct_q = direct_q.where(JournalEntry.posting_date >= from_date)
    if to_date:
        direct_q = direct_q.where(JournalEntry.posting_date <= to_date)
    direct = {"operating": ZERO, "investing": ZERO, "financing": ZERO}
    inflow = outflow = ZERO
    for _, debit, credit, source_type in db.execute(direct_q).all():
        movement = _money(Decimal(debit) - Decimal(credit))
        inflow += _money(debit)
        outflow += _money(credit)
        category = "investing" if source_type in {"asset_capitalisation", "asset_disposal", "asset_depreciation"} else (
            "financing" if source_type in {"equity", "financing"} else "operating")
        direct[category] += movement

    # Indirect view: posted operating profit plus working-capital movement, excluding
    # cash accounts because their movement is already reported in the direct view.
    pl_q = (select(Account.account_type, JournalLine.debit, JournalLine.credit)
            .select_from(JournalLine)
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .join(Account, Account.id == JournalLine.account_id)
            .where(JournalEntry.company_id == company_id, JournalEntry.status.in_(POSTED_STATUSES),
                   Account.company_id == company_id,
                   Account.account_type.in_(["revenue", "expense", "asset", "liability"])))
    if from_date:
        pl_q = pl_q.where(JournalEntry.posting_date >= from_date)
    if to_date:
        pl_q = pl_q.where(JournalEntry.posting_date <= to_date)
    profit = ZERO
    working_capital = ZERO
    for account_type, debit, credit in db.execute(pl_q).all():
        debit, credit = _money(debit), _money(credit)
        if account_type == "revenue":
            profit += credit - debit
        elif account_type == "expense":
            profit -= debit - credit
        elif account_type == "asset":
            working_capital -= debit - credit
        elif account_type == "liability":
            working_capital += credit - debit
    return {"company_id": company_id, "from_date": from_date, "to_date": to_date,
            "direct": {key: str(_money(value)) for key, value in direct.items()},
            "cash_inflow": str(_money(inflow)), "cash_outflow": str(_money(outflow)),
            "net_cash_movement": str(_money(inflow - outflow)),
            "indirect": {"operating_profit": str(_money(profit)),
                         "working_capital_movement": str(_money(working_capital)),
                         "net_cash_movement": str(_money(profit + working_capital))}}
