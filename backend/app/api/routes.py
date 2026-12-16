
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import String, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.finance_routes import _post_source_journal, post_invoice_gl, post_payment_gl
from app.core.config import settings
from app.core.db import get_db
from app.core.timeutil import business_date, utcnow
from app.domain.models import (
    Account,
    ApprovalRecord,
    Attachment,
    AuditEvent,
    AuthSession,
    BankAccount,
    BankReconciliation,
    BillOfMaterial,
    BillOfMaterialLine,
    Company,
    DocumentLink,
    FiscalPeriod,
    FixedAsset,
    GoodsReceipt,
    GoodsReceiptLine,
    GroupCompany,
    GroupMember,
    IntegrationEvent,
    InventoryBalance,
    InventoryCycleCount,
    InventoryLot,
    InventoryMovement,
    InventoryPolicy,
    Invoice,
    InvoiceLine,
    Item,
    JournalEntry,
    JournalLine,
    LandedCost,
    Lead,
    LedgerConsolidation,
    MaintenanceAsset,
    MaintenanceWorkOrder,
    Notification,
    NumberSequence,
    Opportunity,
    Party,
    Payment,
    PipelineStage,
    PostingProfile,
    PriceList,
    PriceListLine,
    Project,
    ProjectMilestone,
    ProjectTask,
    ProjectTimeEntry,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseRequest,
    PurchaseRequestLine,
    ReportRun,
    RequestForQuote,
    RequestForQuoteLine,
    Role,
    RolePermission,
    SalesDelivery,
    SalesDeliveryLine,
    SalesOrder,
    SalesOrderLine,
    SalesQuote,
    SalesQuoteLine,
    SavedReport,
    SecurityEvent,
    SmtpSetting,
    SsoSetting,
    StockTransfer,
    StockTransferLine,
    SupplierInvoiceMatch,
    SupplierQuote,
    SupplierQuoteLine,
    Task,
    Tenant,
    TreasuryAccount,
    User,
    UserRole,
    Warehouse,
    WorkOrder,
)
from app.domain.period_guard import find_blocked_period
from app.security.mfa import generate_secret, verify_totp
from app.security.rules import (
    create_access_token,
    create_refresh_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    normalize_permissions,
    validate_password,
    verify_password,
)
from app.security.secretbox import decrypt_secret, encrypt_secret
from app.security.service import (
    current_principal,
    is_wildcard,
    permissions_for_user,
    principal_from_token,
    require_permission,
)
from app.security.sod import require_approved_record, require_distinct_actor, require_version, validate_role_permissions
from app.services.email_sender import send_email
from app.services.pdf_maker import build_document, pdf_text

from .schemas import (
    AccountCreate,
    AllocationCreate,
    ApprovalCreate,
    ApprovalDecision,
    BankAccountCreate,
    BillOfMaterialCreate,
    BillOfMaterialLineCreate,
    ChallanIn,
    ChangePasswordRequest,
    CompanyCreate,
    CycleCountCreate,
    FiscalPeriodCreate,
    GoodsReceiptCreate,
    IntegratedSalesInvoiceCreate,
    InventoryLotCreate,
    InventoryMovementCreate,
    InventoryPolicyCreate,
    InventoryReservation,
    InvoiceCreate,
    ItemCreate,
    ItemUpdate,
    JournalCreate,
    LandedCostCreate,
    LedgerConsolidationCreate,
    LoginRequest,
    LogoutRequest,
    MaintenanceAssetCreate,
    MaintenanceWorkOrderCreate,
    NumberSequenceCreate,
    OrderConfirmation,
    PartyCreate,
    PaymentCreate,
    PostingProfileCreate,
    PriceListCreate,
    ProjectCreate,
    ProjectMilestoneCreate,
    ProjectTaskCreate,
    PurchaseOrderCreate,
    PurchaseRequestCreate,
    QuoteConversion,
    RefreshRequest,
    ReportRunCreate,
    RFQCreate,
    RoleCreate,
    SalesDeliveryCreate,
    SalesOrderCreate,
    SalesQuoteCreate,
    SavedReportCreate,
    SendInvoiceEmailRequest,
    SmtpSettingCreate,
    SsoSettingCreate,
    StockTransferCreate,
    SupplierInvoiceIntegratedCreate,
    SupplierQuoteConversion,
    SupplierQuoteCreate,
    TenantCreate,
    TreasuryAccountCreate,
    UserCreate,
    UserRoleAssignment,
    WarehouseCreate,
    WorkOrderCreate,
    WorkOrderIssue,
    WorkOrderReceipt,
)
from .tenant import entity_for_company, require_company_access, validate_account_ids

router = APIRouter(prefix="/api/v1")
def audit(db: Session, action: str, entity_type: str, entity_id: int | str, details: str = "", actor: str = "system", company_id: int | None = None):
    db.add(AuditEvent(company_id=company_id, actor=actor, action=action, entity_type=entity_type, entity_id=str(entity_id), details=details))
def _cancel_document(db: Session, obj, allowed: set[str], entity_type: str, principal: dict):
    """Shared cancel transition for operational documents (Phase 2C).

    Only documents in a pre-commitment state may be cancelled; anything
    already delivered/posted/received must go through its reversal path.
    """
    if obj.status not in allowed:
        raise HTTPException(409, f"Only documents in {sorted(allowed)} may be cancelled (current: {obj.status})")
    obj.status = "cancelled"
    audit(db, "cancel", entity_type, obj.id, obj.number, actor=str(principal["sub"]), company_id=obj.company_id)
    db.commit(); db.refresh(obj)
    return obj


def require_open_period(db: Session, company_id: int, at_date):
    blocked = find_blocked_period(db, company_id, at_date)
    if blocked: raise HTTPException(409, f"Period {blocked.code} is {blocked.status}; postings on {at_date} are not allowed")
    return blocked

def require_approved_action(db: Session, approval_id: int | None, company_id: int, entity_type: str, entity_id: int | str, action: str):
    if not approval_id:
        raise HTTPException(409, f"Approved {action} record is required")
    approval = db.get(ApprovalRecord, approval_id)
    try:
        require_approved_record(approval, company_id, entity_type, str(entity_id), action)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return approval

def invoice_view(obj: Invoice):
    return {
        "id": obj.id, "number": obj.number, "invoice_type": obj.invoice_type,
        "party_id": obj.party_id, "invoice_date": obj.invoice_date, "due_date": obj.due_date,
        "currency": obj.currency, "exchange_rate": str(obj.exchange_rate),
        "subtotal": str(obj.subtotal), "tax_amount": str(obj.tax_amount),
        "total_amount": str(obj.total_amount), "base_amount": str(obj.base_amount),
        "paid_amount": str(obj.paid_amount), "outstanding": str(obj.outstanding), "status": obj.status,
    }
@router.post("/companies")
def create_company(data: CompanyCreate, db: Session = Depends(get_db), principal=Depends(require_permission("super_admin:*"))):
    obj = Company(**data.model_dump())
    db.add(obj); db.flush(); audit(db, "create", "company", obj.id, obj.name, actor=str(principal["sub"]), company_id=obj.id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "code": obj.code, "name": obj.name, "base_currency": obj.base_currency}
@router.get("/companies")
def list_companies(db: Session = Depends(get_db), principal=Depends(current_principal)):
    if is_wildcard(principal):
        companies = db.scalars(select(Company)).all()
    else:
        sub = str(principal.get("sub", ""))
        user = db.get(User, int(sub)) if sub.isdigit() else None
        companies = _user_accessible_companies(db, user) if user else []
    return [{"id": x.id, "code": x.code, "name": x.name, "base_currency": x.base_currency} for x in companies]
@router.post("/accounts")
def create_account(data: AccountCreate, db: Session = Depends(get_db), principal=Depends(require_permission("finance:configure"))):
    require_company_access(principal, data.company_id)
    obj = Account(**data.model_dump())
    db.add(obj); db.commit(); db.refresh(obj)
    return {"id": obj.id, "code": obj.code, "name": obj.name, "account_type": obj.account_type}
@router.get("/accounts")
def list_accounts(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Account).where(Account.company_id == company_id).order_by(Account.code)
    return [{"id": x.id, "code": x.code, "name": x.name, "account_type": x.account_type} for x in db.scalars(q).all()]
@router.get("/journal-entries")
def list_journal_entries(company_id: int, db: Session = Depends(get_db),
                         principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = (select(JournalEntry).options(selectinload(JournalEntry.lines))
         .where(JournalEntry.company_id == company_id)
         .order_by(JournalEntry.posting_date.desc(), JournalEntry.id.desc()))
    rows = []
    for x in db.scalars(q).all():
        rows.append({"id": x.id, "reference": x.reference, "description": x.description, "status": x.status,
                     "posting_date": x.posting_date, "source_type": x.source_type, "source_id": x.source_id,
                     "reversal_of_id": x.reversal_of_id,
                     "total_debit": str(sum((line.debit for line in x.lines), Decimal("0"))),
                     "total_credit": str(sum((line.credit for line in x.lines), Decimal("0")))})
    return rows


@router.post("/journal-entries")
def create_journal(data: JournalCreate, db: Session = Depends(get_db), principal=Depends(require_permission("finance:journal_create"))):
    require_company_access(principal, data.company_id)
    validate_account_ids(db, data.company_id, [line.account_id for line in data.lines])
    obj = JournalEntry(company_id=data.company_id, reference=data.reference, description=data.description)
    for line in data.lines:
        if line.debit < 0 or line.credit < 0 or (line.debit and line.credit):
            raise HTTPException(400, "Each line must contain a non-negative debit OR credit")
        obj.lines.append(JournalLine(**line.model_dump()))
    try: obj.assert_balanced()
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    db.add(obj); db.commit(); db.refresh(obj)
    return {"id": obj.id, "reference": obj.reference, "status": obj.status}
@router.post("/journal-entries/{entry_id}/post")
def post_journal(entry_id: int, approval_id: int = Query(..., ge=1), db: Session = Depends(get_db),
                 principal=Depends(require_permission("finance:journal_post"))):
    obj = entity_for_company(db, JournalEntry, entry_id, principal, "Journal entry")
    validate_account_ids(db, obj.company_id, [line.account_id for line in obj.lines])
    require_open_period(db, obj.company_id, obj.posting_date)
    require_approved_action(db, approval_id, obj.company_id, "journal_entry", obj.id, "journal_post")
    try: obj.post()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    audit(db, "post", "journal_entry", obj.id, obj.reference, actor=str(principal["sub"])); db.commit()
    return {"id": obj.id, "status": obj.status, "posted_at": obj.posted_at}
@router.get("/trial-balance")
def trial_balance(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = (select(Account.code, Account.name, func.coalesce(func.sum(JournalLine.debit), 0), func.coalesce(func.sum(JournalLine.credit), 0))
         .join(JournalLine, JournalLine.account_id == Account.id)
         .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
         .where(Account.company_id == company_id, JournalEntry.status.in_(["posted", "reversed"]))
         .group_by(Account.id, Account.code, Account.name).order_by(Account.code))
    return [{"code": c, "account": n, "debit": str(d), "credit": str(cr), "balance": str(Decimal(d)-Decimal(cr))} for c,n,d,cr in db.execute(q).all()]
@router.post("/parties")
def create_party(data: PartyCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    obj = Party(**data.model_dump()); db.add(obj); db.flush(); audit(db, "create", data.party_type, obj.id, obj.name, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "code": obj.code, "name": obj.name, "party_type": obj.party_type, "gstin": obj.gstin}
@router.get("/parties")
def list_parties(company_id: int, party_type: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Party).where(Party.company_id == company_id)
    if party_type: q = q.where(Party.party_type == party_type)
    q = q.order_by(Party.name)
    return [{"id": x.id, "code": x.code, "name": x.name, "party_type": x.party_type, "gstin": x.gstin, "credit_limit": str(x.credit_limit)} for x in db.scalars(q).all()]
@router.post("/fiscal-periods")
def create_fiscal_period(data: FiscalPeriodCreate, db: Session = Depends(get_db), principal=Depends(require_permission("finance:configure"))):
    require_company_access(principal, data.company_id)
    obj = FiscalPeriod(**data.model_dump())
    try: obj.validate_dates()
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    db.add(obj); db.commit(); db.refresh(obj)
    return {"id": obj.id, "code": obj.code, "name": obj.name, "status": obj.status}
@router.get("/fiscal-periods")
def list_fiscal_periods(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(FiscalPeriod).where(FiscalPeriod.company_id == company_id).order_by(FiscalPeriod.start_date)
    return [{"id": x.id, "code": x.code, "name": x.name, "start_date": x.start_date, "end_date": x.end_date, "status": x.status} for x in db.scalars(q).all()]
@router.post("/number-sequences")
def create_number_sequence(data: NumberSequenceCreate, db: Session = Depends(get_db), principal=Depends(require_permission("finance:configure"))):
    require_company_access(principal, data.company_id)
    obj = NumberSequence(**data.model_dump()); db.add(obj); db.commit(); db.refresh(obj)
    return {"id": obj.id, "document_type": obj.document_type, "prefix": obj.prefix, "next_number": obj.next_number}
@router.get("/number-sequences")
def list_number_sequences(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(NumberSequence).where(NumberSequence.company_id == company_id).order_by(NumberSequence.document_type)
    return [{"id": x.id, "company_id": x.company_id, "document_type": x.document_type, "prefix": x.prefix,
             "next_number": x.next_number, "padding": x.padding} for x in db.scalars(q).all()]
@router.post("/bank-accounts")
def create_bank_account(data: BankAccountCreate, db: Session = Depends(get_db), principal=Depends(require_permission("finance:configure"))):
    require_company_access(principal, data.company_id)
    if data.gl_account_id is not None:
        gl = db.get(Account, data.gl_account_id)
        if not gl or gl.company_id != data.company_id: raise HTTPException(404, "GL account not found for company")
    obj = BankAccount(**data.model_dump()); db.add(obj); db.commit(); db.refresh(obj)
    return {"id": obj.id, "code": obj.code, "name": obj.name, "currency": obj.currency}
@router.get("/bank-accounts")
def list_bank_accounts(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(BankAccount).where(BankAccount.company_id == company_id).order_by(BankAccount.code)
    return [{"id": x.id, "code": x.code, "name": x.name, "currency": x.currency, "active": x.active} for x in db.scalars(q).all()]


@router.get("/warehouses")
def list_warehouses(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Warehouse).where(Warehouse.company_id == company_id).order_by(Warehouse.code)
    return [{"id": x.id, "code": x.code, "name": x.name} for x in db.scalars(q).all()]


@router.post("/warehouses")
def create_warehouse(data: WarehouseCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    existing = db.scalar(select(Warehouse).where(Warehouse.company_id == data.company_id, Warehouse.code == data.code))
    if existing: raise HTTPException(409, f"Warehouse code {data.code} already exists")
    obj = Warehouse(**data.model_dump())
    db.add(obj); db.commit()
    return {"id": obj.id, "code": obj.code, "name": obj.name}


@router.get("/items")
def list_items(company_id: int, q: str = "", db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    qry = select(Item).where(Item.company_id == company_id)
    if q.strip():
        pattern = f"%{q.strip().lower()}%"
        qry = qry.where((func.lower(Item.sku).like(pattern)) | (func.lower(Item.name).like(pattern)))
    qry = qry.order_by(Item.sku)
    return [{"id": x.id, "sku": x.sku, "name": x.name, "unit": x.unit, "active": x.active} for x in db.scalars(qry).all()]


@router.post("/items")
def create_item(data: ItemCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    existing = db.scalar(select(Item).where(Item.company_id == data.company_id, Item.sku == data.sku))
    if existing: raise HTTPException(409, f"Item SKU {data.sku} already exists")
    obj = Item(**data.model_dump())
    db.add(obj); db.commit()
    return {"id": obj.id, "sku": obj.sku, "name": obj.name, "unit": obj.unit, "active": obj.active}


@router.put("/items/{item_id}")
def update_item(item_id: int, data: ItemUpdate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    obj = db.get(Item, item_id)
    if not obj: raise HTTPException(404, "Item not found")
    require_company_access(principal, obj.company_id)
    payload = data.model_dump(exclude_unset=True)
    for k, v in payload.items():
        setattr(obj, k, v)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "sku": obj.sku, "name": obj.name, "unit": obj.unit, "active": obj.active}
def next_number(db: Session, company_id: int, document_type: str) -> str:
    seq = db.scalar(select(NumberSequence).where(NumberSequence.company_id == company_id, NumberSequence.document_type == document_type))
    if not seq: raise HTTPException(409, f"Number sequence not configured for {document_type}")
    return seq.issue()
@router.post("/invoices")
def create_invoice(data: InvoiceCreate, db: Session = Depends(get_db), principal=Depends(require_permission("finance:invoice"))):
    require_company_access(principal, data.company_id)
    party = db.get(Party, data.party_id)
    expected_type = "customer" if data.invoice_type == "ar" else "supplier"
    if not party or party.company_id != data.company_id: raise HTTPException(404, "Party not found for company")
    if party.party_type != expected_type: raise HTTPException(409, f"{data.invoice_type.upper()} invoice requires a {expected_type}")
    number = data.number or next_number(db, data.company_id, f"{data.invoice_type}_invoice")
    obj = Invoice(company_id=data.company_id, party_id=data.party_id, invoice_type=data.invoice_type,
                  number=number, invoice_date=data.invoice_date, due_date=data.due_date,
                  currency=data.currency, exchange_rate=data.exchange_rate, description=data.description)
    obj.lines = [InvoiceLine(**line.model_dump()) for line in data.lines]
    try: obj.recalculate()
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    db.add(obj); db.flush(); audit(db, "create", f"{data.invoice_type}_invoice", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return invoice_view(obj)
@router.post("/invoices/{invoice_id}/post")
def post_invoice(invoice_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("finance:invoice"))):
    obj = db.scalar(select(Invoice).options(selectinload(Invoice.lines)).where(Invoice.id == invoice_id))
    if not obj: raise HTTPException(404, "Invoice not found")
    require_company_access(principal, obj.company_id)
    require_open_period(db, obj.company_id, obj.invoice_date)
    try: obj.post()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    # Atomic GL posting (Phase 2B): the journal posts in the same transaction;
    # a missing posting profile fails the whole post with 409 and the status
    # change is rolled back, instead of diverging subledger vs GL.
    entry = post_invoice_gl(db, obj, actor=str(principal["sub"]))
    audit(db, "post", f"{obj.invoice_type}_invoice", obj.id, obj.number, actor=str(principal["sub"]), company_id=obj.company_id); db.commit(); db.refresh(obj)
    return invoice_view(obj) | {"journal_entry_id": entry.id if entry else None}
@router.get("/invoices")
def list_invoices(company_id: int, invoice_type: str | None = None, status: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Invoice).where(Invoice.company_id == company_id)
    if invoice_type: q = q.where(Invoice.invoice_type == invoice_type)
    if status: q = q.where(Invoice.status == status)
    q = q.order_by(Invoice.due_date, Invoice.number)
    return [invoice_view(x) for x in db.scalars(q).all()]
@router.get("/payments")
def list_payments(company_id: int, db: Session = Depends(get_db),
                  principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Payment).where(Payment.company_id == company_id).order_by(Payment.payment_date.desc(), Payment.id.desc())
    return [{"id": x.id, "reference": x.reference, "party_id": x.party_id, "payment_type": x.payment_type,
             "payment_date": x.payment_date, "amount": str(x.amount), "base_amount": str(x.base_amount),
             "exchange_rate": str(x.exchange_rate), "unallocated_amount": str(x.unallocated_amount),
             "bank_account_id": x.bank_account_id, "status": x.status,
             "tds_section": x.tds_section, "tds_amount": str(x.tds_amount), "challan_ref": x.challan_ref}
            for x in db.scalars(q).all()]


@router.post("/payments")
def create_payment(data: PaymentCreate, db: Session = Depends(get_db), principal=Depends(require_permission("finance:payment"))):
    require_company_access(principal, data.company_id)
    party = db.get(Party, data.party_id)
    expected_type = "customer" if data.payment_type == "receipt" else "supplier"
    if not party or party.company_id != data.company_id: raise HTTPException(404, "Party not found for company")
    if party.party_type != expected_type: raise HTTPException(409, f"{data.payment_type.title()} requires a {expected_type}")
    if data.bank_account_id is not None:
        bank = db.get(BankAccount, data.bank_account_id)
        if not bank or bank.company_id != data.company_id: raise HTTPException(404, "Bank account not found for company")
    require_open_period(db, data.company_id, data.payment_date)
    # TDS/TCS withholding (Phase 3): resolved from the configured rate table
    # before the payment exists, so an unconfigured section fails atomically.
    from app.domain.models import TdsRate
    section = (data.tds_section or "").strip().upper()
    tds_rate = Decimal("0"); tds_amount = Decimal("0.00")
    if section:
        rate_row = db.scalar(select(TdsRate).where(
            TdsRate.company_id == data.company_id, TdsRate.section == section, TdsRate.active.is_(True)))
        if not rate_row:
            raise HTTPException(409, f"TDS/TCS section {section} is not configured for this company")
        tds_rate = Decimal(rate_row.rate_pct)
        if Decimal(data.amount) >= Decimal(rate_row.threshold_amount or 0):
            tds_amount = (Decimal(data.amount) * tds_rate / Decimal("100")).quantize(Decimal("0.01"))
    payload = data.model_dump()
    payload.update(tds_section=section, tds_rate_pct=tds_rate, tds_amount=tds_amount)
    obj = Payment(**payload, unallocated_amount=data.amount)
    db.add(obj); db.flush()
    # Atomic GL posting (Phase 2B): same transaction as the payment itself;
    # missing profile/accounts fail the create with 409 and persist nothing.
    entry = post_payment_gl(db, obj, actor=str(principal["sub"]))
    audit(db, "post", data.payment_type, obj.id, obj.reference, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "reference": obj.reference, "exchange_rate": str(obj.exchange_rate),
            "amount": str(obj.amount), "base_amount": str(obj.base_amount),
            "unallocated_amount": str(obj.unallocated_amount), "status": obj.status,
            "tds_section": obj.tds_section, "tds_rate_pct": str(obj.tds_rate_pct),
            "tds_amount": str(obj.tds_amount), "challan_ref": obj.challan_ref,
            "journal_entry_id": entry.id if entry else None}
@router.patch("/payments/{payment_id}/tds-challan")
def mark_tds_challan(payment_id: int, data: ChallanIn, db: Session = Depends(get_db),
                     principal=Depends(require_permission("finance:payment"))):
    """Record the government challan reference for a withholding payment."""
    payment = db.get(Payment, payment_id)
    if not payment: raise HTTPException(404, "Payment not found")
    require_company_access(principal, payment.company_id)
    if not Decimal(payment.tds_amount or 0) > 0:
        raise HTTPException(409, "Payment has no tax withheld to deposit against a challan")
    payment.challan_ref = data.challan_ref.strip()
    audit(db, "tds_challan", "payment", payment.id, payment.challan_ref, actor=str(principal["sub"]), company_id=payment.company_id)
    db.commit(); db.refresh(payment)
    return {"id": payment.id, "challan_ref": payment.challan_ref, "tds_section": payment.tds_section,
            "tds_amount": str(payment.tds_amount)}


@router.post("/payments/{payment_id}/allocate")
def allocate_payment(payment_id: int, data: AllocationCreate, db: Session = Depends(get_db),
                     principal=Depends(require_permission("finance:payment"))):
    payment = db.scalar(select(Payment).options(selectinload(Payment.allocations)).where(Payment.id == payment_id))
    if not payment: raise HTTPException(404, "Payment not found")
    require_company_access(principal, payment.company_id)
    invoice = db.get(Invoice, data.invoice_id)
    if not invoice: raise HTTPException(404, "Invoice not found")
    if payment.company_id != invoice.company_id or payment.party_id != invoice.party_id:
        raise HTTPException(409, "Payment and invoice must belong to the same company and party")
    expected_invoice = "ar" if payment.payment_type == "receipt" else "ap"
    if invoice.invoice_type != expected_invoice: raise HTTPException(409, "Payment type does not match invoice type")
    try: payment.allocate(invoice, data.amount)
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    audit(db, "allocate", "payment", payment.id, f"invoice={invoice.number}; amount={data.amount}", actor=str(principal["sub"]), company_id=payment.company_id)
    db.commit(); db.refresh(payment); db.refresh(invoice)
    return {"payment_id": payment.id, "invoice_id": invoice.id, "allocated": str(data.amount), "payment_unallocated": str(payment.unallocated_amount), "invoice_outstanding": str(invoice.outstanding), "invoice_status": invoice.status}
@router.get("/ageing")
def ageing(company_id: int, invoice_type: str = Query(pattern="^(ar|ap)$"), as_of: date = Query(default_factory=business_date), db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Invoice).where(Invoice.company_id == company_id, Invoice.invoice_type == invoice_type, Invoice.status.in_(["open", "partially_paid"]))
    buckets = {"current": Decimal("0"), "1-30": Decimal("0"), "31-60": Decimal("0"), "61-90": Decimal("0"), "90+": Decimal("0")}
    items = []
    for obj in db.scalars(q).all():
        bucket = obj.ageing_bucket(as_of); buckets[bucket] += obj.outstanding
        items.append({"invoice_id": obj.id, "number": obj.number, "party_id": obj.party_id, "due_date": obj.due_date, "outstanding": str(obj.outstanding), "bucket": bucket})
    return {"company_id": company_id, "invoice_type": invoice_type, "as_of": as_of, "buckets": {k: str(v) for k,v in buckets.items()}, "items": items}
def sales_view(obj):
    return {"id": obj.id, "number": obj.number, "customer_id": obj.customer_id,
            "status": obj.status, "currency": obj.currency, "subtotal": str(obj.subtotal),
            "discount_amount": str(obj.discount_amount), "tax_amount": str(obj.tax_amount),
            "total_amount": str(obj.total_amount)}
def ensure_customer(db: Session, company_id: int, customer_id: int):
    customer = db.get(Party, customer_id)
    if not customer or customer.company_id != company_id or customer.party_type != "customer":
        raise HTTPException(404, "Customer not found for company")
    return customer
def ensure_items(db: Session, company_id: int, item_ids: list[int]):
    found = db.scalars(select(Item).where(Item.company_id == company_id, Item.id.in_(item_ids))).all()
    if len({x.id for x in found}) != len(set(item_ids)):
        raise HTTPException(404, "One or more items were not found for company")
@router.post("/price-lists")
def create_price_list(data: PriceListCreate, db: Session = Depends(get_db), principal=Depends(require_permission("sales:configure"))):
    require_company_access(principal, data.company_id)
    from app.domain.sales_rules import validate_validity
    try: validate_validity(data.valid_from, data.valid_until)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    ensure_items(db, data.company_id, [x.item_id for x in data.lines])
    obj = PriceList(company_id=data.company_id, code=data.code, name=data.name, currency=data.currency,
                    valid_from=data.valid_from, valid_until=data.valid_until)
    obj.lines = [PriceListLine(**x.model_dump()) for x in data.lines]
    db.add(obj); db.flush(); audit(db, "create", "price_list", obj.id, obj.code, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "code": obj.code, "name": obj.name, "currency": obj.currency, "active": obj.active}
@router.get("/price-lists")
def list_price_lists(company_id: int, active_on: date | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(PriceList).where(PriceList.company_id == company_id)
    if active_on: q = q.where(PriceList.active.is_(True), PriceList.valid_from <= active_on, PriceList.valid_until >= active_on)
    return [{"id": x.id, "code": x.code, "name": x.name, "currency": x.currency,
             "valid_from": x.valid_from, "valid_until": x.valid_until, "active": x.active} for x in db.scalars(q.order_by(PriceList.code)).all()]
@router.post("/sales-quotes")
def create_sales_quote(data: SalesQuoteCreate, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    require_company_access(principal, data.company_id)
    from app.domain.sales_rules import validate_validity
    ensure_customer(db, data.company_id, data.customer_id)
    ensure_items(db, data.company_id, [x.item_id for x in data.lines])
    try: validate_validity(data.quote_date, data.valid_until)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    number = data.number or next_number(db, data.company_id, "sales_quote")
    obj = SalesQuote(company_id=data.company_id, customer_id=data.customer_id, number=number,
                     quote_date=data.quote_date, valid_until=data.valid_until, currency=data.currency, notes=data.notes)
    obj.lines = [SalesQuoteLine(**x.model_dump()) for x in data.lines]
    try: obj.recalculate()
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    db.add(obj); db.flush(); audit(db, "create", "sales_quote", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj); return sales_view(obj)
@router.post("/sales-quotes/{quote_id}/send")
def send_sales_quote(quote_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    obj = db.scalar(select(SalesQuote).options(selectinload(SalesQuote.lines)).where(SalesQuote.id == quote_id))
    if not obj: raise HTTPException(404, "Sales quotation not found")
    require_company_access(principal, obj.company_id)
    try: obj.send()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    audit(db, "send", "sales_quote", obj.id, obj.number, actor=str(principal["sub"])); db.commit(); return sales_view(obj)
@router.post("/sales-quotes/{quote_id}/cancel")
def cancel_sales_quote(quote_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    obj = entity_for_company(db, SalesQuote, quote_id, principal, "Sales quotation")
    _cancel_document(db, obj, {"draft", "sent"}, "sales_quote", principal)
    return sales_view(obj)


@router.get("/sales-quotes")
def list_sales_quotes(company_id: int, status: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(SalesQuote).where(SalesQuote.company_id == company_id)
    if status: q = q.where(SalesQuote.status == status)
    return [sales_view(x) | {"quote_date": x.quote_date, "valid_until": x.valid_until} for x in db.scalars(q.order_by(SalesQuote.quote_date.desc())).all()]
@router.post("/sales-orders")
def create_sales_order(data: SalesOrderCreate, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    require_company_access(principal, data.company_id)
    from app.domain.sales_rules import validate_delivery_promise
    ensure_customer(db, data.company_id, data.customer_id)
    ensure_items(db, data.company_id, [x.item_id for x in data.lines])
    try: validate_delivery_promise(data.order_date, data.promised_date)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    number = data.number or next_number(db, data.company_id, "sales_order")
    obj = SalesOrder(company_id=data.company_id, customer_id=data.customer_id, number=number,
                     order_date=data.order_date, promised_date=data.promised_date, currency=data.currency)
    obj.lines = [SalesOrderLine(**x.model_dump()) for x in data.lines]
    try: obj.recalculate()
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    db.add(obj); db.flush(); audit(db, "create", "sales_order", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj); return sales_view(obj)
@router.post("/sales-quotes/{quote_id}/convert")
def convert_quote(quote_id: int, data: QuoteConversion, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    from app.domain.sales_rules import validate_delivery_promise
    quote = db.scalar(select(SalesQuote).options(selectinload(SalesQuote.lines)).where(SalesQuote.id == quote_id))
    if not quote: raise HTTPException(404, "Sales quotation not found")
    require_company_access(principal, quote.company_id)
    if quote.status not in {"sent", "accepted"}: raise HTTPException(409, "Only sent or accepted quotations may be converted")
    try: validate_delivery_promise(data.order_date, data.promised_date)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    number = data.order_number or next_number(db, quote.company_id, "sales_order")
    order = SalesOrder(company_id=quote.company_id, customer_id=quote.customer_id, quote_id=quote.id,
                       number=number, order_date=data.order_date, promised_date=data.promised_date, currency=quote.currency)
    order.lines = [SalesOrderLine(item_id=x.item_id, description=x.description, quantity=x.quantity,
                                  unit_price=x.unit_price, discount_percent=x.discount_percent, tax_rate=x.tax_rate) for x in quote.lines]
    order.recalculate(); quote.status = "converted"; db.add(order); db.flush()
    audit(db, "convert", "sales_quote", quote.id, f"order={order.number}", actor=str(principal["sub"]), company_id=quote.company_id); db.commit(); db.refresh(order)
    return sales_view(order)
@router.post("/sales-orders/{order_id}/confirm")
def confirm_sales_order(order_id: int, data: OrderConfirmation, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    from app.domain.sales_rules import check_credit_limit
    order = db.scalar(select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.id == order_id))
    if not order: raise HTTPException(404, "Sales order not found")
    require_company_access(principal, order.company_id)
    if order.status != "draft": raise HTTPException(409, "Only draft sales orders may be confirmed")
    customer = db.get(Party, order.customer_id); order.recalculate()
    receivables = db.scalar(select(func.coalesce(func.sum(Invoice.total_amount - Invoice.paid_amount), 0)).where(
        Invoice.company_id == order.company_id, Invoice.party_id == order.customer_id,
        Invoice.invoice_type == "ar", Invoice.status.in_(["open", "partially_paid"]))) or Decimal("0")
    pending = db.scalar(select(func.coalesce(func.sum(SalesOrder.total_amount), 0)).where(
        SalesOrder.company_id == order.company_id, SalesOrder.customer_id == order.customer_id,
        SalesOrder.status == "confirmed", SalesOrder.id != order.id)) or Decimal("0")
    try: exposure = check_credit_limit(customer.credit_limit, receivables, pending, order.total_amount)
    except ValueError as exc:
        if not data.override_credit: raise HTTPException(409, str(exc)) from exc
        if not data.override_reason.strip(): raise HTTPException(400, "Credit override reason is required") from exc
        require_approved_action(db, data.approval_id, order.company_id, "sales_order", order.id, "credit_override")
        exposure = Decimal(receivables) + Decimal(pending) + Decimal(order.total_amount)
        audit(db, "credit_override", "sales_order", order.id, data.override_reason, actor=str(principal["sub"]), company_id=order.company_id)
    order.status = "confirmed"; audit(db, "confirm", "sales_order", order.id, f"exposure={exposure}", actor=str(principal["sub"]), company_id=order.company_id)
    db.commit(); return sales_view(order) | {"credit_exposure": str(exposure)}
@router.post("/sales-orders/{order_id}/cancel")
def cancel_sales_order(order_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    obj = entity_for_company(db, SalesOrder, order_id, principal, "Sales order")
    _cancel_document(db, obj, {"draft", "confirmed"}, "sales_order", principal)
    return sales_view(obj)


@router.post("/sales-orders/{order_id}/invoice")
def invoice_sales_order(order_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    order = db.scalar(select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.id == order_id))
    if not order: raise HTTPException(404, "Sales order not found")
    require_company_access(principal, order.company_id)
    if order.status != "confirmed": raise HTTPException(409, "Only confirmed sales orders may be invoiced")
    number = next_number(db, order.company_id, "ar_invoice")
    invoice = Invoice(company_id=order.company_id, party_id=order.customer_id, invoice_type="ar", number=number,
                      invoice_date=business_date(), due_date=business_date(), currency=order.currency,
                      description=f"Sales order {order.number}")
    invoice.lines = [InvoiceLine(description=x.description, quantity=x.quantity,
                                 unit_price=(Decimal(x.unit_price) * (Decimal('100') - Decimal(x.discount_percent)) / Decimal('100')),
                                 tax_rate=x.tax_rate) for x in order.lines]
    invoice.recalculate(); db.add(invoice); db.flush(); order.status = "invoiced"
    audit(db, "invoice", "sales_order", order.id, f"invoice={invoice.number}", actor=str(principal["sub"])); db.commit(); db.refresh(invoice)
    return invoice_view(invoice)
@router.get("/sales-orders")
def list_sales_orders(company_id: int, status: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(SalesOrder).where(SalesOrder.company_id == company_id)
    if status: q = q.where(SalesOrder.status == status)
    return [sales_view(x) | {"order_date": x.order_date, "promised_date": x.promised_date} for x in db.scalars(q.order_by(SalesOrder.order_date.desc())).all()]



def procurement_view(obj):
    return {"id": obj.id, "number": obj.number, "status": obj.status, "currency": obj.currency,
            "subtotal": str(obj.subtotal), "discount_amount": str(obj.discount_amount),
            "tax_amount": str(obj.tax_amount), "total_amount": str(obj.total_amount)}


def ensure_supplier(db: Session, company_id: int, supplier_id: int):
    supplier = db.get(Party, supplier_id)
    if not supplier or supplier.company_id != company_id or supplier.party_type != "supplier":
        raise HTTPException(404, "Supplier not found for company")
    return supplier


@router.post("/purchase-requests")
def create_purchase_request(data: PurchaseRequestCreate, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    require_company_access(principal, data.company_id)
    from app.domain.procurement_rules import validate_required_date
    ensure_items(db, data.company_id, [x.item_id for x in data.lines])
    try: validate_required_date(data.request_date, data.required_date)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    number = data.number or next_number(db, data.company_id, "purchase_request")
    obj = PurchaseRequest(company_id=data.company_id, number=number, request_date=data.request_date,
                          required_date=data.required_date, requester=data.requester,
                          department=data.department, justification=data.justification)
    obj.lines = [PurchaseRequestLine(**x.model_dump()) for x in data.lines]
    db.add(obj); db.flush(); audit(db, "create", "purchase_request", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "number": obj.number, "status": obj.status, "required_date": obj.required_date}


@router.post("/purchase-requests/{request_id}/submit")
def submit_purchase_request(request_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    obj = db.scalar(select(PurchaseRequest).options(selectinload(PurchaseRequest.lines)).where(PurchaseRequest.id == request_id))
    if not obj: raise HTTPException(404, "Purchase request not found")
    require_company_access(principal, obj.company_id)
    try: obj.submit()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    audit(db, "submit", "purchase_request", obj.id, obj.number, actor=str(principal["sub"])); db.commit()
    return {"id": obj.id, "number": obj.number, "status": obj.status}


@router.post("/purchase-requests/{request_id}/cancel")
def cancel_purchase_request(request_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    obj = entity_for_company(db, PurchaseRequest, request_id, principal, "Purchase request")
    _cancel_document(db, obj, {"draft", "submitted"}, "purchase_request", principal)
    return {"id": obj.id, "number": obj.number, "status": obj.status}


@router.get("/purchase-requests")
def list_purchase_requests(company_id: int, status: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(PurchaseRequest).where(PurchaseRequest.company_id == company_id)
    if status: q = q.where(PurchaseRequest.status == status)
    return [{"id": x.id, "number": x.number, "request_date": x.request_date, "required_date": x.required_date,
             "requester": x.requester, "department": x.department, "status": x.status} for x in db.scalars(q.order_by(PurchaseRequest.request_date.desc())).all()]


@router.post("/rfqs")
def create_rfq(data: RFQCreate, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    require_company_access(principal, data.company_id)
    from app.domain.procurement_rules import validate_quote_window
    ensure_items(db, data.company_id, [x.item_id for x in data.lines])
    if data.purchase_request_id:
        req = db.get(PurchaseRequest, data.purchase_request_id)
        if not req or req.company_id != data.company_id: raise HTTPException(404, "Purchase request not found for company")
    try: validate_quote_window(data.rfq_date, data.response_due)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    number = data.number or next_number(db, data.company_id, "rfq")
    obj = RequestForQuote(company_id=data.company_id, purchase_request_id=data.purchase_request_id,
                          number=number, rfq_date=data.rfq_date, response_due=data.response_due,
                          currency=data.currency, notes=data.notes)
    obj.lines = [RequestForQuoteLine(**x.model_dump()) for x in data.lines]
    db.add(obj); db.flush(); audit(db, "create", "rfq", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "number": obj.number, "status": obj.status, "response_due": obj.response_due}


@router.post("/rfqs/{rfq_id}/issue")
def issue_rfq(rfq_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    obj = db.scalar(select(RequestForQuote).options(selectinload(RequestForQuote.lines)).where(RequestForQuote.id == rfq_id))
    if not obj: raise HTTPException(404, "RFQ not found")
    require_company_access(principal, obj.company_id)
    try: obj.issue()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    audit(db, "issue", "rfq", obj.id, obj.number, actor=str(principal["sub"])); db.commit()
    return {"id": obj.id, "number": obj.number, "status": obj.status}


@router.post("/rfqs/{rfq_id}/cancel")
def cancel_rfq(rfq_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    obj = entity_for_company(db, RequestForQuote, rfq_id, principal, "RFQ")
    _cancel_document(db, obj, {"draft", "issued"}, "rfq", principal)
    return {"id": obj.id, "number": obj.number, "status": obj.status}


@router.get("/rfqs")
def list_rfqs(company_id: int, status: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(RequestForQuote).where(RequestForQuote.company_id == company_id)
    if status: q = q.where(RequestForQuote.status == status)
    return [{"id": x.id, "number": x.number, "rfq_date": x.rfq_date, "response_due": x.response_due,
             "currency": x.currency, "status": x.status} for x in db.scalars(q.order_by(RequestForQuote.rfq_date.desc())).all()]


@router.get("/supplier-quotes")
def list_supplier_quotes(company_id: int, db: Session = Depends(get_db),
                         principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(SupplierQuote).where(SupplierQuote.company_id == company_id).order_by(SupplierQuote.quote_date.desc(), SupplierQuote.id.desc())
    return [{"id": x.id, "rfq_id": x.rfq_id, "supplier_id": x.supplier_id, "number": x.number,
             "quote_date": x.quote_date, "valid_until": x.valid_until, "promised_date": x.promised_date,
             "currency": x.currency, "status": x.status, "total_amount": str(x.total_amount)}
            for x in db.scalars(q).all()]


@router.post("/supplier-quotes")
def create_supplier_quote(data: SupplierQuoteCreate, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    require_company_access(principal, data.company_id)
    from app.domain.sales_rules import validate_delivery_promise, validate_validity
    ensure_supplier(db, data.company_id, data.supplier_id)
    ensure_items(db, data.company_id, [x.item_id for x in data.lines])
    rfq = db.get(RequestForQuote, data.rfq_id)
    if not rfq or rfq.company_id != data.company_id: raise HTTPException(404, "RFQ not found for company")
    if rfq.status != "issued": raise HTTPException(409, "Supplier quotations require an issued RFQ")
    try:
        validate_validity(data.quote_date, data.valid_until)
        validate_delivery_promise(data.quote_date, data.promised_date)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    obj = SupplierQuote(company_id=data.company_id, rfq_id=data.rfq_id, supplier_id=data.supplier_id,
                        number=data.number, quote_date=data.quote_date, valid_until=data.valid_until,
                        promised_date=data.promised_date, currency=data.currency)
    obj.lines = [SupplierQuoteLine(**x.model_dump()) for x in data.lines]
    try: obj.recalculate()
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    db.add(obj); db.flush(); audit(db, "receive", "supplier_quote", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj); return procurement_view(obj) | {"supplier_id": obj.supplier_id, "rfq_id": obj.rfq_id}


@router.get("/rfqs/{rfq_id}/comparison")
def compare_supplier_quotes(rfq_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    from app.domain.procurement_rules import choose_best_quote
    rfq = entity_for_company(db, RequestForQuote, rfq_id, principal, "RFQ")
    quotes = db.scalars(select(SupplierQuote).where(SupplierQuote.company_id == rfq.company_id, SupplierQuote.rfq_id == rfq_id, SupplierQuote.status == "received")).all()
    try: best_id, _, _ = choose_best_quote([(x.id, x.total_amount, x.promised_date) for x in quotes])
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    return {"rfq_id": rfq_id, "recommended_quote_id": best_id, "basis": "lowest total, then earliest promise",
            "quotes": [{"id": x.id, "number": x.number, "supplier_id": x.supplier_id,
                        "promised_date": x.promised_date, "total_amount": str(x.total_amount),
                        "recommended": x.id == best_id} for x in sorted(quotes, key=lambda q: (q.total_amount, q.promised_date or date.max))]}


@router.post("/purchase-orders")
def create_purchase_order(data: PurchaseOrderCreate, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    require_company_access(principal, data.company_id)
    from app.domain.sales_rules import validate_delivery_promise
    ensure_supplier(db, data.company_id, data.supplier_id)
    ensure_items(db, data.company_id, [x.item_id for x in data.lines])
    try: validate_delivery_promise(data.order_date, data.promised_date)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    number = data.number or next_number(db, data.company_id, "purchase_order")
    obj = PurchaseOrder(company_id=data.company_id, supplier_id=data.supplier_id, number=number,
                        order_date=data.order_date, promised_date=data.promised_date, currency=data.currency)
    obj.lines = [PurchaseOrderLine(**x.model_dump()) for x in data.lines]
    try: obj.recalculate()
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    db.add(obj); db.flush(); audit(db, "create", "purchase_order", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj); return procurement_view(obj)


@router.post("/supplier-quotes/{quote_id}/convert")
def convert_supplier_quote(quote_id: int, data: SupplierQuoteConversion, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    from app.domain.sales_rules import validate_delivery_promise
    quote = db.scalar(select(SupplierQuote).options(selectinload(SupplierQuote.lines)).where(SupplierQuote.id == quote_id))
    if not quote: raise HTTPException(404, "Supplier quotation not found")
    require_company_access(principal, quote.company_id)
    if quote.status != "received": raise HTTPException(409, "Only received supplier quotations may be converted")
    promised = data.promised_date or quote.promised_date
    try: validate_delivery_promise(data.order_date, promised)
    except ValueError as exc: raise HTTPException(400, str(exc)) from exc
    number = data.order_number or next_number(db, quote.company_id, "purchase_order")
    order = PurchaseOrder(company_id=quote.company_id, supplier_id=quote.supplier_id, supplier_quote_id=quote.id,
                          number=number, order_date=data.order_date, promised_date=promised, currency=quote.currency)
    order.lines = [PurchaseOrderLine(item_id=x.item_id, description=x.description, quantity=x.quantity,
                                     unit_price=x.unit_price, discount_percent=x.discount_percent, tax_rate=x.tax_rate)
                   for x in quote.lines]
    order.recalculate(); quote.status = "converted"; db.add(order); db.flush()
    audit(db, "convert", "supplier_quote", quote.id, f"purchase_order={order.number}", actor=str(principal["sub"]), company_id=quote.company_id)
    db.commit(); db.refresh(order); return procurement_view(order)


@router.post("/purchase-orders/{order_id}/confirm")
def confirm_purchase_order(order_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    obj = db.scalar(select(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).where(PurchaseOrder.id == order_id))
    if not obj: raise HTTPException(404, "Purchase order not found")
    require_company_access(principal, obj.company_id)
    try: obj.confirm()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    audit(db, "confirm", "purchase_order", obj.id, obj.number, actor=str(principal["sub"])); db.commit(); return procurement_view(obj)


@router.post("/purchase-orders/{order_id}/cancel")
def cancel_purchase_order(order_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    obj = entity_for_company(db, PurchaseOrder, order_id, principal, "Purchase order")
    _cancel_document(db, obj, {"draft", "confirmed"}, "purchase_order", principal)
    return procurement_view(obj)


@router.get("/purchase-orders")
def list_purchase_orders(company_id: int, status: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(PurchaseOrder).where(PurchaseOrder.company_id == company_id)
    if status: q = q.where(PurchaseOrder.status == status)
    return [procurement_view(x) | {"supplier_id": x.supplier_id, "order_date": x.order_date,
                                   "promised_date": x.promised_date} for x in db.scalars(q.order_by(PurchaseOrder.order_date.desc())).all()]


@router.post("/purchase-orders/{order_id}/receipts")
def create_goods_receipt(order_id: int, data: GoodsReceiptCreate, db: Session = Depends(get_db),
                         principal=Depends(require_permission("procurement:write"))):
    from app.domain.procurement_rules import apply_receipt
    order = db.scalar(select(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).where(PurchaseOrder.id == order_id))
    if not order: raise HTTPException(404, "Purchase order not found")
    require_company_access(principal, order.company_id)
    require_open_period(db, order.company_id, data.receipt_date)
    if order.status not in {"confirmed", "partially_received"}: raise HTTPException(409, "Purchase order is not open for receipt")
    warehouse_id = data.warehouse_id
    if warehouse_id:
        ensure_inventory_entities(db, order.company_id, order.lines[0].item_id, warehouse_id)
    else:
        warehouse = db.scalar(select(Warehouse).where(Warehouse.company_id == order.company_id, Warehouse.code == "MAIN"))
        warehouse = warehouse or db.scalar(select(Warehouse).where(Warehouse.company_id == order.company_id).order_by(Warehouse.id))
        if not warehouse: raise HTTPException(404, "Warehouse not found for company")
        warehouse_id = warehouse.id
    by_id = {x.id: x for x in order.lines}
    receipt_lines = []
    try:
        for incoming in data.lines:
            line = by_id.get(incoming.purchase_order_line_id)
            if not line: raise HTTPException(404, "Purchase order line not found")
            ensure_inventory_entities(db, order.company_id, line.item_id, warehouse_id)
            line.received_quantity, _, _ = apply_receipt(line.quantity, line.received_quantity, incoming.quantity)
            receipt_lines.append(GoodsReceiptLine(purchase_order_line_id=line.id, item_id=line.item_id, quantity=incoming.quantity))
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    all_received = all(Decimal(x.received_quantity) == Decimal(x.quantity) for x in order.lines)
    order.status = "received" if all_received else "partially_received"
    number = data.number or next_number(db, order.company_id, "goods_receipt")
    receipt = GoodsReceipt(company_id=order.company_id, purchase_order_id=order.id, number=number,
                           receipt_date=data.receipt_date, warehouse_id=warehouse_id, notes=data.notes,
                           lines=receipt_lines)
    db.add(receipt); db.flush(); audit(db, "receive", "purchase_order", order.id, f"receipt={receipt.number}", actor=str(principal["sub"]), company_id=order.company_id)
    try:
        for receipt_line in receipt.lines:
            po_line = by_id[receipt_line.purchase_order_line_id]
            record_inventory_movement(db, company_id=order.company_id, item_id=receipt_line.item_id,
                                      warehouse_id=warehouse_id, movement_type="receipt",
                                      movement_date=data.receipt_date, quantity=receipt_line.quantity,
                                      unit_cost=po_line.unit_price, reference_type="goods_receipt",
                                      reference_id=str(receipt.id), notes=data.notes, actor=str(principal["sub"]))
    except HTTPException:
        db.rollback()
        raise
    db.commit(); db.refresh(receipt)
    return {"id": receipt.id, "number": receipt.number, "purchase_order_id": order.id,
            "order_status": order.status, "receipt_date": receipt.receipt_date}


@router.get("/goods-receipts")
def list_goods_receipts(company_id: int, purchase_order_id: int | None = None, status: str | None = None,
                        db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = (select(GoodsReceipt).options(selectinload(GoodsReceipt.lines))
         .where(GoodsReceipt.company_id == company_id))
    if purchase_order_id: q = q.where(GoodsReceipt.purchase_order_id == purchase_order_id)
    if status: q = q.where(GoodsReceipt.status == status)
    q = q.order_by(GoodsReceipt.receipt_date.desc(), GoodsReceipt.id.desc())
    return [{"id": x.id, "company_id": x.company_id, "purchase_order_id": x.purchase_order_id,
             "number": x.number, "receipt_date": x.receipt_date, "warehouse_id": x.warehouse_id,
             "status": x.status, "notes": x.notes,
             "lines": [{"id": line.id, "purchase_order_line_id": line.purchase_order_line_id,
                        "item_id": line.item_id, "quantity": str(line.quantity)} for line in x.lines]}
            for x in db.scalars(q).all()]



def ensure_inventory_entities(db: Session, company_id: int, item_id: int, warehouse_id: int):
    item = db.get(Item, item_id); warehouse = db.get(Warehouse, warehouse_id)
    if not item or item.company_id != company_id: raise HTTPException(404, "Item not found for company")
    if not warehouse or warehouse.company_id != company_id: raise HTTPException(404, "Warehouse not found for company")
    return item, warehouse


def get_inventory_policy(db: Session, company_id: int, item_id: int, warehouse_id: int):
    return db.scalar(select(InventoryPolicy).where(InventoryPolicy.company_id == company_id,
        InventoryPolicy.item_id == item_id, InventoryPolicy.warehouse_id == warehouse_id))


def get_inventory_balance(db: Session, company_id: int, item_id: int, warehouse_id: int):
    balance = db.scalar(select(InventoryBalance).where(InventoryBalance.company_id == company_id,
        InventoryBalance.item_id == item_id, InventoryBalance.warehouse_id == warehouse_id))
    if not balance:
        balance = InventoryBalance(company_id=company_id, item_id=item_id, warehouse_id=warehouse_id)
        db.add(balance); db.flush()
    return balance


@router.get("/inventory/policies")
def list_inventory_policies(company_id: int, db: Session = Depends(get_db),
                            principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(InventoryPolicy).where(InventoryPolicy.company_id == company_id).order_by(InventoryPolicy.item_id, InventoryPolicy.warehouse_id)
    return [{"id": x.id, "item_id": x.item_id, "warehouse_id": x.warehouse_id, "tracking_mode": x.tracking_mode,
             "costing_method": x.costing_method or "weighted_average",
             "reorder_point": str(x.reorder_point), "reorder_quantity": str(x.reorder_quantity), "allow_negative": x.allow_negative}
            for x in db.scalars(q).all()]


@router.post("/inventory/policies")
def create_inventory_policy(data: InventoryPolicyCreate, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:write"))):
    require_company_access(principal, data.company_id)
    ensure_inventory_entities(db, data.company_id, data.item_id, data.warehouse_id)
    existing = get_inventory_policy(db, data.company_id, data.item_id, data.warehouse_id)
    if existing: raise HTTPException(409, "Inventory policy already exists for item and warehouse")
    obj = InventoryPolicy(**data.model_dump()); db.add(obj); db.flush()
    audit(db, "create", "inventory_policy", obj.id, f"item={obj.item_id}; warehouse={obj.warehouse_id}", actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "item_id": obj.item_id, "warehouse_id": obj.warehouse_id,
            "tracking_mode": obj.tracking_mode, "costing_method": obj.costing_method or "weighted_average",
            "reorder_point": str(obj.reorder_point),
            "reorder_quantity": str(obj.reorder_quantity), "allow_negative": obj.allow_negative}


def _lot_for(db: Session, company_id: int, item_id: int, warehouse_id: int, lot_number: str,
             create_if_missing: bool = False, unit_cost: Decimal | None = None,
             expiry_date=None) -> InventoryLot:
    lot = db.scalar(select(InventoryLot).where(
        InventoryLot.company_id == company_id, InventoryLot.item_id == item_id,
        InventoryLot.warehouse_id == warehouse_id, InventoryLot.lot_number == lot_number))
    if lot:
        return lot
    if not create_if_missing:
        raise HTTPException(404, "Lot not found for item/warehouse")
    lot = InventoryLot(company_id=company_id, item_id=item_id, warehouse_id=warehouse_id,
                       lot_number=lot_number, initial_quantity=Decimal("0"),
                       remaining_quantity=Decimal("0"), unit_cost=unit_cost or Decimal("0"),
                       expiry_date=expiry_date)
    db.add(lot); db.flush()
    return lot


def record_inventory_movement(db: Session, *, company_id: int, item_id: int, warehouse_id: int,
                              movement_type: str, movement_date, quantity: Decimal, unit_cost: Decimal | None = None,
                              reference_type: str = "manual", reference_id: str = "", lot_number: str | None = None,
                              serial_number: str | None = None, notes: str = "", approval_id: int | None = None,
                              actor: str = "system", expiry_date=None, require_adjustment_approval: bool = True):
    """Single source of truth for stock movements and balance updates (used by manual and GRN postings).

    Costing follows the inventory policy: ``fifo`` consumes lot layers
    oldest-first and maintains lot quantities; serial-tracked items always
    use FIFO lot layers. GRN receipts without lot cover fail FIFO issues
    with 409 rather than silently repricing.
    """
    from app.domain.inventory_rules import (
        apply_movement,
        consume_fifo,
        fifo_value,
        issue_value,
        signed_quantity,
        validate_tracking,
        weighted_average,
    )
    ensure_inventory_entities(db, company_id, item_id, warehouse_id)
    require_open_period(db, company_id, movement_date)
    policy = get_inventory_policy(db, company_id, item_id, warehouse_id)
    tracking = policy.tracking_mode if policy else "none"
    costing = (policy.costing_method if policy and policy.costing_method else "weighted_average")
    if tracking == "serial": costing = "fifo"
    allow_negative = policy.allow_negative if policy else False
    balance = get_inventory_balance(db, company_id, item_id, warehouse_id)
    if movement_type in {"adjustment_in", "adjustment_out"} and require_adjustment_approval:
        require_approved_action(db, approval_id, company_id, "inventory_balance", balance.id, "inventory_adjustment")
    lots = []
    if costing == "fifo":
        lots = db.scalars(select(InventoryLot).where(
            InventoryLot.company_id == company_id, InventoryLot.item_id == item_id,
            InventoryLot.warehouse_id == warehouse_id,
            InventoryLot.remaining_quantity > 0).order_by(InventoryLot.id)).all()
    try:
        if costing != "fifo" or tracking == "serial":
            validate_tracking(tracking, quantity, lot_number, serial_number)
        new_on_hand = apply_movement(balance.on_hand_quantity, movement_type, quantity, allow_negative)
        if movement_type in {"opening", "receipt", "adjustment_in"}:
            cost = unit_cost if unit_cost is not None else balance.average_cost or Decimal("0")
            if costing == "fifo":
                movement_value = (Decimal(quantity) * Decimal(cost)).quantize(Decimal("0.01"))
                new_value = Decimal(balance.inventory_value) + movement_value
                balance.inventory_value = new_value
                balance.average_cost = ((new_value / new_on_hand).quantize(Decimal("0.01")) if new_on_hand else Decimal("0"))
                if lot_number:
                    lot = _lot_for(db, company_id, item_id, warehouse_id, lot_number,
                                   create_if_missing=True, unit_cost=cost, expiry_date=expiry_date)
                    if expiry_date is not None: lot.expiry_date = expiry_date
                else:
                    lot = InventoryLot(company_id=company_id, item_id=item_id, warehouse_id=warehouse_id,
                                       lot_number=f"AUTO-{movement_type}-{movement_date}", initial_quantity=Decimal("0"),
                                       remaining_quantity=Decimal("0"), unit_cost=cost, expiry_date=expiry_date)
                    db.add(lot); db.flush()
                lot.initial_quantity = Decimal(lot.initial_quantity) + Decimal(quantity)
                lot.remaining_quantity = Decimal(lot.remaining_quantity) + Decimal(quantity)
                lot.unit_cost = cost
            else:
                _, new_average, new_value = weighted_average(balance.on_hand_quantity, balance.average_cost, quantity, cost)
                movement_value = Decimal(quantity) * Decimal(cost)
                balance.average_cost = new_average
                balance.inventory_value = new_value
        else:
            if costing == "fifo":
                layers = [(Decimal(lot.remaining_quantity), Decimal(lot.unit_cost)) for lot in lots]
                consumed, movement_value = consume_fifo(layers, Decimal(quantity))
                # consume_fifo returns only the layers it touched, so the
                # consumed list is intentionally shorter than lots.
                for lot, (taken, _cost) in zip(lots, consumed, strict=False):
                    lot.remaining_quantity = Decimal(lot.remaining_quantity) - taken
                balance.inventory_value = fifo_value([(Decimal(lot.remaining_quantity), Decimal(lot.unit_cost)) for lot in lots])
                balance.average_cost = ((Decimal(balance.inventory_value) / new_on_hand).quantize(Decimal("0.01"))
                                        if new_on_hand else Decimal("0"))
            else:
                movement_value = issue_value(quantity, balance.average_cost)
                balance.inventory_value = max(Decimal(balance.inventory_value) - movement_value, Decimal("0"))
            if tracking == "lot" and lot_number:
                lot = _lot_for(db, company_id, item_id, warehouse_id, lot_number)
                lot.remaining_quantity = Decimal(lot.remaining_quantity) - Decimal(quantity)
                if lot.remaining_quantity < 0: raise HTTPException(409, "Lot quantity would go negative")
        balance.on_hand_quantity = new_on_hand
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    movement = InventoryMovement(company_id=company_id, item_id=item_id, warehouse_id=warehouse_id,
                                 movement_type=movement_type, movement_date=movement_date, quantity=quantity,
                                 signed_quantity=signed_quantity(movement_type, quantity),
                                 unit_cost=(movement_value / Decimal(quantity)).quantize(Decimal("0.01"))
                                 if unit_cost is None and costing == "fifo" else
                                 (unit_cost if unit_cost is not None else balance.average_cost),
                                 movement_value=movement_value, reference_type=reference_type,
                                 reference_id=reference_id, lot_number=lot_number, serial_number=serial_number,
                                 notes=notes)
    db.add(movement); db.flush()
    audit(db, "post", "inventory_movement", movement.id, f"type={movement_type}; qty={quantity}", actor=actor, company_id=company_id)
    movement._costing_method = costing
    return movement, balance


@router.get("/inventory/movements")
def list_inventory_movements(company_id: int, item_id: int | None = None, warehouse_id: int | None = None, db: Session = Depends(get_db),
                             principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(InventoryMovement).where(InventoryMovement.company_id == company_id)
    if item_id: q = q.where(InventoryMovement.item_id == item_id)
    if warehouse_id: q = q.where(InventoryMovement.warehouse_id == warehouse_id)
    return [{"id": x.id, "movement_date": x.movement_date, "item_id": x.item_id,
             "warehouse_id": x.warehouse_id, "movement_type": x.movement_type,
             "quantity": str(x.quantity), "signed_quantity": str(x.signed_quantity),
             "unit_cost": str(x.unit_cost), "movement_value": str(x.movement_value),
             "reference_type": x.reference_type, "reference_id": x.reference_id,
             "lot_number": x.lot_number, "serial_number": x.serial_number}
            for x in db.scalars(q.order_by(InventoryMovement.movement_date.desc(), InventoryMovement.id.desc())).all()]


@router.post("/inventory/movements")
def create_inventory_movement(data: InventoryMovementCreate, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:write"))):
    require_company_access(principal, data.company_id)
    movement, balance = record_inventory_movement(
        db, company_id=data.company_id, item_id=data.item_id, warehouse_id=data.warehouse_id,
        movement_type=data.movement_type, movement_date=data.movement_date, quantity=data.quantity,
        unit_cost=data.unit_cost, reference_type=data.reference_type, reference_id=data.reference_id,
        lot_number=data.lot_number, serial_number=data.serial_number, notes=data.notes,
        approval_id=data.approval_id, actor=str(principal["sub"]), expiry_date=data.expiry_date)
    db.commit(); db.refresh(movement)
    return {"id": movement.id, "movement_type": movement.movement_type, "quantity": str(movement.quantity),
            "on_hand": str(balance.on_hand_quantity), "average_cost": str(balance.average_cost),
            "inventory_value": str(balance.inventory_value), "movement_value": str(movement.movement_value),
            "unit_cost": str(movement.unit_cost), "costing_method": getattr(movement, "_costing_method", "weighted_average")}


@router.get("/inventory/lots")
def list_inventory_lots(company_id: int, item_id: int | None = None, warehouse_id: int | None = None,
                        expiring_within_days: int | None = None,
                        db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(InventoryLot).where(InventoryLot.company_id == company_id)
    if item_id: q = q.where(InventoryLot.item_id == item_id)
    if warehouse_id: q = q.where(InventoryLot.warehouse_id == warehouse_id)
    if expiring_within_days is not None:
        q = q.where(InventoryLot.expiry_date.isnot(None),
                    InventoryLot.expiry_date <= business_date() + timedelta(days=expiring_within_days))
    rows = []
    for lot in db.scalars(q.order_by(InventoryLot.expiry_date, InventoryLot.id)).all():
        rows.append({"id": lot.id, "item_id": lot.item_id, "warehouse_id": lot.warehouse_id,
                     "lot_number": lot.lot_number, "initial_quantity": str(lot.initial_quantity),
                     "remaining_quantity": str(lot.remaining_quantity), "unit_cost": str(lot.unit_cost),
                     "value": str((Decimal(lot.remaining_quantity) * Decimal(lot.unit_cost)).quantize(Decimal("0.01"))),
                     "expiry_date": lot.expiry_date,
                     "days_to_expiry": (lot.expiry_date - business_date()).days if lot.expiry_date else None})
    return rows


@router.post("/inventory/lots")
def create_inventory_lot(data: InventoryLotCreate, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:write"))):
    require_company_access(principal, data.company_id)
    ensure_inventory_entities(db, data.company_id, data.item_id, data.warehouse_id)
    existing = db.scalar(select(InventoryLot).where(
        InventoryLot.company_id == data.company_id, InventoryLot.item_id == data.item_id,
        InventoryLot.warehouse_id == data.warehouse_id, InventoryLot.lot_number == data.lot_number))
    if existing: raise HTTPException(409, "Lot already exists for this item and warehouse")
    lot = InventoryLot(company_id=data.company_id, item_id=data.item_id, warehouse_id=data.warehouse_id,
                       lot_number=data.lot_number, initial_quantity=data.initial_quantity,
                       remaining_quantity=data.initial_quantity, unit_cost=data.unit_cost,
                       expiry_date=data.expiry_date)
    db.add(lot); db.flush()
    balance = get_inventory_balance(db, data.company_id, data.item_id, data.warehouse_id)
    balance.on_hand_quantity = Decimal(balance.on_hand_quantity) + Decimal(data.initial_quantity)
    balance.inventory_value = Decimal(balance.inventory_value) + Decimal(data.initial_quantity) * Decimal(data.unit_cost)
    balance.average_cost = ((Decimal(balance.inventory_value) / Decimal(balance.on_hand_quantity)).quantize(Decimal("0.01"))
                            if balance.on_hand_quantity else Decimal("0"))
    audit(db, "create", "inventory_lot", lot.id, lot.lot_number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(lot)
    return {"id": lot.id, "item_id": lot.item_id, "warehouse_id": lot.warehouse_id, "lot_number": lot.lot_number,
            "initial_quantity": str(lot.initial_quantity), "remaining_quantity": str(lot.remaining_quantity),
            "unit_cost": str(lot.unit_cost), "expiry_date": lot.expiry_date}


@router.post("/inventory/cycle-counts")
def create_cycle_count(data: CycleCountCreate, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:write"))):
    require_company_access(principal, data.company_id)
    ensure_inventory_entities(db, data.company_id, data.item_id, data.warehouse_id)
    balance = get_inventory_balance(db, data.company_id, data.item_id, data.warehouse_id)
    system_qty = Decimal(balance.on_hand_quantity)
    counted_qty = Decimal(data.counted_quantity)
    variance_qty = counted_qty - system_qty
    unit_cost = Decimal(balance.average_cost)
    variance_value = (variance_qty * unit_cost).quantize(Decimal("0.01"))
    movement_id = None
    movement_type = "adjustment_in" if variance_qty > 0 else "adjustment_out"
    if variance_qty != 0:
        movement, balance = record_inventory_movement(
            db, company_id=data.company_id, item_id=data.item_id, warehouse_id=data.warehouse_id,
            movement_type=movement_type, movement_date=data.count_date, quantity=abs(variance_qty),
            unit_cost=unit_cost, reference_type="cycle_count", reference_id="",
            notes=data.notes or "Cycle count adjustment", actor=str(principal["sub"]),
            require_adjustment_approval=False)
        movement_id = movement.id
    count = InventoryCycleCount(company_id=data.company_id, item_id=data.item_id, warehouse_id=data.warehouse_id,
                                count_date=data.count_date, system_quantity=system_qty,
                                counted_quantity=counted_qty, variance_quantity=variance_qty,
                                variance_value=variance_value, unit_cost=unit_cost, movement_id=movement_id,
                                counted_by=str(principal["sub"]), notes=data.notes)
    db.add(count); db.commit(); db.refresh(count)
    return {"id": count.id, "item_id": count.item_id, "warehouse_id": count.warehouse_id,
            "system_quantity": str(count.system_quantity), "counted_quantity": str(count.counted_quantity),
            "variance_quantity": str(count.variance_quantity), "variance_value": str(count.variance_value),
            "unit_cost": str(count.unit_cost), "movement_id": count.movement_id, "count_date": count.count_date}


@router.get("/inventory/cycle-counts")
def list_cycle_counts(company_id: int, item_id: int | None = None, warehouse_id: int | None = None,
                      db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(InventoryCycleCount).where(InventoryCycleCount.company_id == company_id)
    if item_id: q = q.where(InventoryCycleCount.item_id == item_id)
    if warehouse_id: q = q.where(InventoryCycleCount.warehouse_id == warehouse_id)
    return [{"id": x.id, "item_id": x.item_id, "warehouse_id": x.warehouse_id, "count_date": x.count_date,
             "system_quantity": str(x.system_quantity), "counted_quantity": str(x.counted_quantity),
             "variance_quantity": str(x.variance_quantity), "variance_value": str(x.variance_value),
             "unit_cost": str(x.unit_cost), "movement_id": x.movement_id, "counted_by": x.counted_by,
             "notes": x.notes, "created_at": x.created_at}
            for x in db.scalars(q.order_by(InventoryCycleCount.count_date.desc(), InventoryCycleCount.id.desc())).all()]


@router.get("/inventory/balances")
def list_inventory_balances(company_id: int, warehouse_id: int | None = None, item_id: int | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    from app.domain.inventory_rules import reorder_status
    q = select(InventoryBalance).where(InventoryBalance.company_id == company_id)
    if warehouse_id: q = q.where(InventoryBalance.warehouse_id == warehouse_id)
    if item_id: q = q.where(InventoryBalance.item_id == item_id)
    result=[]
    for x in db.scalars(q.order_by(InventoryBalance.warehouse_id, InventoryBalance.item_id)).all():
        policy = get_inventory_policy(db, company_id, x.item_id, x.warehouse_id)
        point = policy.reorder_point if policy else Decimal("0"); qty = policy.reorder_quantity if policy else Decimal("0")
        available, needs, suggested = reorder_status(x.on_hand_quantity, x.reserved_quantity, point, qty)
        result.append({"item_id": x.item_id, "warehouse_id": x.warehouse_id, "on_hand": str(x.on_hand_quantity),
                       "reserved": str(x.reserved_quantity), "available": str(available),
                       "average_cost": str(x.average_cost), "inventory_value": str(x.inventory_value),
                       "needs_reorder": needs, "suggested_reorder": str(suggested)})
    return result


@router.get("/inventory/ledger")
def inventory_ledger(company_id: int, item_id: int | None = None, warehouse_id: int | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(InventoryMovement).where(InventoryMovement.company_id == company_id)
    if item_id: q = q.where(InventoryMovement.item_id == item_id)
    if warehouse_id: q = q.where(InventoryMovement.warehouse_id == warehouse_id)
    return [{"id": x.id, "movement_date": x.movement_date, "item_id": x.item_id,
             "warehouse_id": x.warehouse_id, "movement_type": x.movement_type,
             "quantity": str(x.quantity), "signed_quantity": str(x.signed_quantity),
             "unit_cost": str(x.unit_cost), "movement_value": str(x.movement_value),
             "reference_type": x.reference_type, "reference_id": x.reference_id,
             "lot_number": x.lot_number, "serial_number": x.serial_number}
            for x in db.scalars(q.order_by(InventoryMovement.movement_date, InventoryMovement.id)).all()]


@router.get("/inventory/reservations")
def list_inventory_reservations(company_id: int, db: Session = Depends(get_db),
                                principal=Depends(require_permission("data:view"))):
    # Reservations are quantities held on InventoryBalance (no separate table).
    require_company_access(principal, company_id)
    q = (select(InventoryBalance)
         .where(InventoryBalance.company_id == company_id, InventoryBalance.reserved_quantity > 0)
         .order_by(InventoryBalance.item_id, InventoryBalance.warehouse_id))
    return [{"id": x.id, "item_id": x.item_id, "warehouse_id": x.warehouse_id,
             "on_hand_quantity": str(x.on_hand_quantity), "reserved_quantity": str(x.reserved_quantity),
             "available_quantity": str(x.available_quantity)}
            for x in db.scalars(q).all()]


@router.post("/inventory/reservations")
def reserve_inventory(data: InventoryReservation, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:write"))):
    require_company_access(principal, data.company_id)
    ensure_inventory_entities(db, data.company_id, data.item_id, data.warehouse_id)
    balance = get_inventory_balance(db, data.company_id, data.item_id, data.warehouse_id)
    available = Decimal(balance.on_hand_quantity) - Decimal(balance.reserved_quantity)
    if data.quantity > available: raise HTTPException(409, "Reservation exceeds available stock")
    balance.reserved_quantity = Decimal(balance.reserved_quantity) + data.quantity
    audit(db, "reserve", "inventory_balance", balance.id, f"quantity={data.quantity}", actor=str(principal["sub"]), company_id=data.company_id)
    db.commit()
    return {"item_id": data.item_id, "warehouse_id": data.warehouse_id,
            "reserved": str(balance.reserved_quantity), "available": str(Decimal(balance.on_hand_quantity)-Decimal(balance.reserved_quantity))}


@router.get("/stock-transfers")
def list_stock_transfers(company_id: int, db: Session = Depends(get_db),
                         principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(StockTransfer).where(StockTransfer.company_id == company_id).order_by(StockTransfer.transfer_date.desc(), StockTransfer.id.desc())
    return [{"id": x.id, "number": x.number, "transfer_date": x.transfer_date,
             "source_warehouse_id": x.source_warehouse_id, "destination_warehouse_id": x.destination_warehouse_id,
             "status": x.status, "notes": x.notes}
            for x in db.scalars(q).all()]


@router.post("/stock-transfers")
def create_stock_transfer(data: StockTransferCreate, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:transfer"))):
    require_company_access(principal, data.company_id)
    if data.source_warehouse_id == data.destination_warehouse_id: raise HTTPException(400, "Transfer warehouses must differ")
    for item_id in {x.item_id for x in data.lines}:
        ensure_inventory_entities(db, data.company_id, item_id, data.source_warehouse_id)
        ensure_inventory_entities(db, data.company_id, item_id, data.destination_warehouse_id)
    number = data.number or next_number(db, data.company_id, "stock_transfer")
    obj = StockTransfer(company_id=data.company_id, number=number, transfer_date=data.transfer_date,
                        source_warehouse_id=data.source_warehouse_id, destination_warehouse_id=data.destination_warehouse_id,
                        notes=data.notes, lines=[StockTransferLine(**x.model_dump()) for x in data.lines])
    db.add(obj); db.flush(); audit(db, "create", "stock_transfer", obj.id, obj.number, actor=str(principal["sub"]), company_id=data.company_id)
    db.commit(); db.refresh(obj)
    return {"id": obj.id, "number": obj.number, "status": obj.status}


@router.post("/stock-transfers/{transfer_id}/post")
def post_stock_transfer(transfer_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:transfer"))):
    from app.domain.inventory_rules import apply_movement, issue_value, validate_tracking
    obj = db.scalar(select(StockTransfer).options(selectinload(StockTransfer.lines)).where(StockTransfer.id == transfer_id))
    if not obj: raise HTTPException(404, "Stock transfer not found")
    require_company_access(principal, obj.company_id)
    if obj.status != "draft": raise HTTPException(409, "Only draft transfers may be posted")
    require_open_period(db, obj.company_id, obj.transfer_date)
    prepared=[]
    try:
        for line in obj.lines:
            source = get_inventory_balance(db, obj.company_id, line.item_id, obj.source_warehouse_id)
            destination = get_inventory_balance(db, obj.company_id, line.item_id, obj.destination_warehouse_id)
            source_policy = get_inventory_policy(db, obj.company_id, line.item_id, obj.source_warehouse_id)
            dest_policy = get_inventory_policy(db, obj.company_id, line.item_id, obj.destination_warehouse_id)
            validate_tracking(source_policy.tracking_mode if source_policy else "none", line.quantity, line.lot_number, line.serial_number)
            validate_tracking(dest_policy.tracking_mode if dest_policy else "none", line.quantity, line.lot_number, line.serial_number)
            source_after = apply_movement(source.on_hand_quantity, "transfer_out", line.quantity, source_policy.allow_negative if source_policy else False)
            destination_after = apply_movement(destination.on_hand_quantity, "transfer_in", line.quantity, True)
            value = issue_value(line.quantity, source.average_cost)
            prepared.append((line, source, destination, source_after, destination_after, value))
        for line, source, destination, source_after, destination_after, value in prepared:
            source.on_hand_quantity=source_after; source.inventory_value=max(Decimal(source.inventory_value)-value,Decimal("0"))
            old_dest_val=Decimal(destination.inventory_value)
            destination.on_hand_quantity=destination_after; destination.inventory_value=old_dest_val+value
            destination.average_cost=((destination.inventory_value/destination.on_hand_quantity).quantize(Decimal("0.01")) if destination.on_hand_quantity else Decimal("0"))
            for movement_type, warehouse_id, signed in [("transfer_out",obj.source_warehouse_id,-Decimal(line.quantity)),("transfer_in",obj.destination_warehouse_id,Decimal(line.quantity))]:
                db.add(InventoryMovement(company_id=obj.company_id,item_id=line.item_id,warehouse_id=warehouse_id,
                    movement_type=movement_type,movement_date=obj.transfer_date,quantity=line.quantity,signed_quantity=signed,
                    unit_cost=source.average_cost,movement_value=value,reference_type="stock_transfer",reference_id=str(obj.id),
                    lot_number=line.lot_number,serial_number=line.serial_number,notes=obj.notes))
        obj.status="posted"; audit(db,"post","stock_transfer",obj.id,obj.number, actor=str(principal["sub"])); db.commit()
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    return {"id": obj.id, "number": obj.number, "status": obj.status}


@router.post("/stock-transfers/{transfer_id}/cancel")
def cancel_stock_transfer(transfer_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("inventory:transfer"))):
    obj = entity_for_company(db, StockTransfer, transfer_id, principal, "Stock transfer")
    _cancel_document(db, obj, {"draft"}, "stock_transfer", principal)
    return {"id": obj.id, "number": obj.number, "status": obj.status}


@router.get("/inventory/reorder-alerts")
def reorder_alerts(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    from app.domain.inventory_rules import reorder_status
    policies = db.scalars(select(InventoryPolicy).where(InventoryPolicy.company_id == company_id, InventoryPolicy.reorder_quantity > 0)).all()
    alerts=[]
    for policy in policies:
        balance=get_inventory_balance(db, company_id, policy.item_id, policy.warehouse_id)
        available, needs, suggested=reorder_status(balance.on_hand_quantity,balance.reserved_quantity,policy.reorder_point,policy.reorder_quantity)
        if needs: alerts.append({"item_id":policy.item_id,"warehouse_id":policy.warehouse_id,"available":str(available),
                                 "reorder_point":str(policy.reorder_point),"suggested_quantity":str(suggested)})
    return alerts



def integration_event(db: Session, company_id: int, key: str, process: str, source_type: str, source_id: int):
    from app.domain.integration_rules import require_idempotency_key
    key=require_idempotency_key(key)
    existing=db.scalar(select(IntegrationEvent).where(IntegrationEvent.company_id==company_id,IntegrationEvent.idempotency_key==key))
    if existing:
        if existing.status=="completed": return existing, True
        raise HTTPException(409,"Integration operation is already processing or failed")
    event=IntegrationEvent(company_id=company_id,idempotency_key=key,process_type=process,source_type=source_type,source_id=str(source_id))
    db.add(event);db.flush();return event,False


def link_documents(db: Session, company_id: int, source_type: str, source_id: int, target_type: str, target_id: int, relationship: str):
    db.add(DocumentLink(company_id=company_id,source_type=source_type,source_id=str(source_id),target_type=target_type,target_id=str(target_id),relationship=relationship))


def complete_event(event: IntegrationEvent, result_type: str, result_id: int, details: str=""):
    event.status="completed";event.result_type=result_type;event.result_id=str(result_id);event.details=details;event.completed_at=utcnow()


@router.post("/integration/posting-profiles")
def create_posting_profile(data: PostingProfileCreate, db: Session = Depends(get_db), principal=Depends(require_permission("integration:operate"))):
    require_company_access(principal, data.company_id)
    account_ids=[x for x in [data.receivable_account_id,data.payable_account_id,data.revenue_account_id,data.inventory_account_id,data.cogs_account_id,data.expense_account_id] if x]
    accounts=db.scalars(select(Account).where(Account.company_id==data.company_id,Account.id.in_(account_ids))).all() if account_ids else []
    if len(accounts)!=len(set(account_ids)): raise HTTPException(404,"One or more posting accounts were not found for company")
    obj=PostingProfile(**data.model_dump());db.add(obj);db.commit();db.refresh(obj)
    return {"id":obj.id,"profile_type":obj.profile_type}


@router.get("/integration/posting-profiles")
def list_posting_profiles(company_id: int, db: Session = Depends(get_db),
                          principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(PostingProfile).where(PostingProfile.company_id == company_id).order_by(PostingProfile.profile_type)
    return [{"id": x.id, "company_id": x.company_id, "profile_type": x.profile_type,
             "receivable_account_id": x.receivable_account_id, "payable_account_id": x.payable_account_id,
             "revenue_account_id": x.revenue_account_id, "inventory_account_id": x.inventory_account_id,
             "cogs_account_id": x.cogs_account_id, "expense_account_id": x.expense_account_id,
             "asset_account_id": x.asset_account_id,
             "accumulated_depreciation_account_id": x.accumulated_depreciation_account_id,
             "depreciation_expense_account_id": x.depreciation_expense_account_id,
             "sales_returns_account_id": x.sales_returns_account_id,
             "clearing_account_id": x.clearing_account_id, "fx_gain_account_id": x.fx_gain_account_id,
             "fx_loss_account_id": x.fx_loss_account_id, "bank_fee_account_id": x.bank_fee_account_id,
             "tax_withheld_account_id": x.tax_withheld_account_id}
            for x in db.scalars(q).all()]


@router.post("/sales-orders/{order_id}/deliver")
def deliver_sales_order(order_id: int, data: SalesDeliveryCreate, db: Session = Depends(get_db), principal=Depends(require_permission("integration:operate"))):
    from app.domain.integration_rules import validate_delivery_quantities
    from app.domain.inventory_rules import apply_movement, issue_value
    order=db.scalar(select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.id==order_id))
    if not order: raise HTTPException(404,"Sales order not found")
    require_company_access(principal, order.company_id)
    require_open_period(db, order.company_id, data.delivery_date)
    if order.status not in {"confirmed","partially_delivered"}: raise HTTPException(409,"Sales order is not open for delivery")
    warehouse=db.get(Warehouse,data.warehouse_id)
    if not warehouse or warehouse.company_id!=order.company_id: raise HTTPException(404,"Warehouse not found for company")
    event,replayed=integration_event(db,order.company_id,data.idempotency_key,"sales_delivery","sales_order",order.id)
    if replayed: return {"replayed":True,"event_id":event.id,"result_type":event.result_type,"result_id":event.result_id}
    order_lines={x.id:x for x in order.lines};prepared=[];delivery_lines=[]
    try:
        for incoming in data.lines:
            line=order_lines.get(incoming.sales_order_line_id)
            if not line: raise HTTPException(404,"Sales order line not found")
            delivered=db.scalar(select(func.coalesce(func.sum(SalesDeliveryLine.quantity),0)).join(SalesDelivery,SalesDelivery.id==SalesDeliveryLine.delivery_id).where(SalesDelivery.sales_order_id==order.id,SalesDelivery.status=="posted",SalesDeliveryLine.sales_order_line_id==line.id)) or Decimal("0")
            _updated,_remaining,_=validate_delivery_quantities(line.quantity,delivered,incoming.quantity)
            balance=get_inventory_balance(db,order.company_id,line.item_id,data.warehouse_id)
            policy=get_inventory_policy(db,order.company_id,line.item_id,data.warehouse_id)
            new_on_hand=apply_movement(balance.on_hand_quantity,"issue",incoming.quantity,policy.allow_negative if policy else False)
            value=issue_value(incoming.quantity,balance.average_cost)
            prepared.append((line,balance,new_on_hand,value,incoming.quantity));delivery_lines.append(SalesDeliveryLine(sales_order_line_id=line.id,item_id=line.item_id,quantity=incoming.quantity,unit_cost=balance.average_cost))
        number=data.number or next_number(db,order.company_id,"sales_delivery")
        delivery=SalesDelivery(company_id=order.company_id,sales_order_id=order.id,number=number,delivery_date=data.delivery_date,warehouse_id=data.warehouse_id,status="posted",notes=data.notes,lines=delivery_lines)
        db.add(delivery);db.flush()
        total_cost=Decimal("0")
        for line,balance,new_on_hand,value,quantity in prepared:
            balance.on_hand_quantity=new_on_hand;balance.inventory_value=max(Decimal(balance.inventory_value)-value,Decimal("0"));total_cost+=value
            db.add(InventoryMovement(company_id=order.company_id,item_id=line.item_id,warehouse_id=data.warehouse_id,movement_type="issue",movement_date=data.delivery_date,quantity=quantity,signed_quantity=-Decimal(quantity),unit_cost=balance.average_cost,movement_value=value,reference_type="sales_delivery",reference_id=str(delivery.id),notes=data.notes))
        all_delivered=True
        for line in order.lines:
            total=db.scalar(select(func.coalesce(func.sum(SalesDeliveryLine.quantity),0)).join(SalesDelivery,SalesDelivery.id==SalesDeliveryLine.delivery_id).where(SalesDelivery.sales_order_id==order.id,SalesDelivery.status=="posted",SalesDeliveryLine.sales_order_line_id==line.id)) or Decimal("0")
            if Decimal(total)<Decimal(line.quantity): all_delivered=False
        order.status="delivered" if all_delivered else "partially_delivered"
        link_documents(db,order.company_id,"sales_order",order.id,"sales_delivery",delivery.id,"fulfilled_by")
        complete_event(event,"sales_delivery",delivery.id,f"cost={total_cost}");audit(db,"deliver","sales_order",order.id,f"delivery={delivery.number}", actor=str(principal["sub"]), company_id=order.company_id);db.commit()
    except ValueError as exc:
        db.rollback();raise HTTPException(409,str(exc)) from exc
    return {"id":delivery.id,"number":delivery.number,"order_status":order.status,"inventory_cost":str(total_cost),"replayed":False}


@router.get("/sales-deliveries")
def list_sales_deliveries(company_id: int, sales_order_id: int | None = None, status: str | None = None,
                          db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = (select(SalesDelivery).options(selectinload(SalesDelivery.lines))
         .where(SalesDelivery.company_id == company_id))
    if sales_order_id: q = q.where(SalesDelivery.sales_order_id == sales_order_id)
    if status: q = q.where(SalesDelivery.status == status)
    q = q.order_by(SalesDelivery.delivery_date.desc(), SalesDelivery.id.desc())
    return [{"id": x.id, "company_id": x.company_id, "sales_order_id": x.sales_order_id,
             "number": x.number, "delivery_date": x.delivery_date, "warehouse_id": x.warehouse_id,
             "status": x.status, "notes": x.notes,
             "lines": [{"id": line.id, "sales_order_line_id": line.sales_order_line_id,
                        "item_id": line.item_id, "quantity": str(line.quantity),
                        "unit_cost": str(line.unit_cost)} for line in x.lines]}
            for x in db.scalars(q).all()]


@router.post("/sales-orders/{order_id}/integrated-invoice")
def integrated_sales_invoice(order_id: int, data: IntegratedSalesInvoiceCreate, db: Session = Depends(get_db), principal=Depends(require_permission("integration:operate"))):
    from app.domain.integration_rules import sales_journal
    order=db.scalar(select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.id==order_id))
    if not order: raise HTTPException(404,"Sales order not found")
    require_company_access(principal, order.company_id)
    require_open_period(db, order.company_id, data.invoice_date)
    if order.status not in {"delivered","partially_delivered"}: raise HTTPException(409,"Sales order must have posted delivery before invoicing")
    event,replayed=integration_event(db,order.company_id,data.idempotency_key,"sales_invoice","sales_order",order.id)
    if replayed:return {"replayed":True,"event_id":event.id,"result_type":event.result_type,"result_id":event.result_id}
    number=next_number(db,order.company_id,"ar_invoice")
    invoice=Invoice(company_id=order.company_id,party_id=order.customer_id,invoice_type="ar",number=number,invoice_date=data.invoice_date,due_date=data.due_date,currency=order.currency,description=f"Sales order {order.number}")
    invoice.lines=[InvoiceLine(description=x.description,quantity=x.quantity,unit_price=(Decimal(x.unit_price)*(Decimal("100")-Decimal(x.discount_percent))/Decimal("100")),tax_rate=x.tax_rate) for x in order.lines]
    invoice.recalculate();db.add(invoice);db.flush()
    cost=db.scalar(select(func.coalesce(func.sum(InventoryMovement.movement_value),0)).where(InventoryMovement.company_id==order.company_id,InventoryMovement.reference_type=="sales_delivery",InventoryMovement.reference_id.in_(select(func.cast(SalesDelivery.id,String)).where(SalesDelivery.sales_order_id==order.id)))) or Decimal("0")
    profile=db.scalar(select(PostingProfile).where(PostingProfile.company_id==order.company_id,PostingProfile.profile_type=="sales"))
    if not (profile and all([profile.receivable_account_id,profile.revenue_account_id,profile.inventory_account_id,profile.cogs_account_id])):
        raise HTTPException(409,"Sales posting profile is incomplete; configure receivable, revenue, inventory and COGS accounts")
    specs=sales_journal(invoice.total_amount,cost);mapping={"accounts_receivable":profile.receivable_account_id,"revenue":profile.revenue_account_id,"inventory":profile.inventory_account_id,"cost_of_goods_sold":profile.cogs_account_id}
    journal=JournalEntry(company_id=order.company_id,reference=f"AR-{invoice.number}",description=f"Integrated sales posting {order.number}",lines=[JournalLine(account_id=mapping[name],memo=invoice.number,debit=debit,credit=credit) for name,debit,credit in specs])
    db.add(journal);db.flush()
    try: journal.post()
    except ValueError as exc: raise HTTPException(409,f"Integrated sales journal cannot post: {exc}") from exc
    db.flush();journal_id=journal.id;link_documents(db,order.company_id,"invoice",invoice.id,"journal_entry",journal.id,"posted_by")
    order.status="invoiced";link_documents(db,order.company_id,"sales_order",order.id,"invoice",invoice.id,"billed_by");complete_event(event,"invoice",invoice.id,f"journal_id={journal_id or ''}");db.commit()
    return invoice_view(invoice)|{"journal_id":journal_id,"replayed":False}


@router.post("/purchase-orders/{order_id}/integrated-supplier-invoice")
def integrated_supplier_invoice(order_id: int,data: SupplierInvoiceIntegratedCreate,db: Session=Depends(get_db), principal=Depends(require_permission("integration:operate"))):
    from app.domain.integration_rules import purchase_journal, three_way_match
    order=db.scalar(select(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).where(PurchaseOrder.id==order_id))
    if not order:raise HTTPException(404,"Purchase order not found")
    require_company_access(principal, order.company_id)
    if order.status not in {"partially_received","received"}:raise HTTPException(409,"Purchase order requires a posted receipt before supplier invoicing")
    event,replayed=integration_event(db,order.company_id,data.idempotency_key,"supplier_invoice","purchase_order",order.id)
    if replayed:return {"replayed":True,"event_id":event.id,"result_type":event.result_type,"result_id":event.result_id}
    lines_by_id={x.id:x for x in order.lines};invoice_lines=[];matches=[];matched=True;qty_var=Decimal("0");price_var=Decimal("0")
    for incoming in data.lines:
        line=lines_by_id.get(incoming.purchase_order_line_id)
        if not line:raise HTTPException(404,"Purchase order line not found")
        outcome=three_way_match(line.quantity,line.received_quantity,incoming.invoiced_quantity,line.unit_price,incoming.unit_price,data.quantity_tolerance,data.price_tolerance_percent)
        matches.append((line,outcome));matched=matched and outcome['matched'];qty_var+=outcome['quantity_variance'];price_var+=outcome['price_variance']
        invoice_lines.append(InvoiceLine(description=line.description,quantity=incoming.invoiced_quantity,unit_price=incoming.unit_price,tax_rate=incoming.tax_rate))
    number=data.number or next_number(db,order.company_id,"ap_invoice")
    invoice=Invoice(company_id=order.company_id,party_id=order.supplier_id,invoice_type="ap",number=number,invoice_date=data.invoice_date,due_date=data.due_date,currency=order.currency,description=f"Purchase order {order.number}",lines=invoice_lines)
    invoice.recalculate();db.add(invoice);db.flush()
    match=SupplierInvoiceMatch(company_id=order.company_id,purchase_order_id=order.id,invoice_id=invoice.id,status="matched" if matched else "exception",quantity_variance=qty_var,price_variance=price_var,details="three-way match",matched_at=utcnow() if matched else None);db.add(match);db.flush()
    journal_id=None
    if matched:
        profile=db.scalar(select(PostingProfile).where(PostingProfile.company_id==order.company_id,PostingProfile.profile_type=="procurement"))
        debit_account=(profile.inventory_account_id or profile.expense_account_id) if profile else None
        if not (profile and debit_account and profile.payable_account_id):
            raise HTTPException(409,"Procurement posting profile is incomplete; configure inventory/expense and payable accounts")
        specs=purchase_journal(invoice.total_amount);mapping={"inventory_or_expense":debit_account,"accounts_payable":profile.payable_account_id}
        journal=JournalEntry(company_id=order.company_id,reference=f"AP-{invoice.number}",description=f"Integrated procurement posting {order.number}",lines=[JournalLine(account_id=mapping[name],memo=invoice.number,debit=debit,credit=credit) for name,debit,credit in specs])
        db.add(journal);db.flush()
        try: journal.post()
        except ValueError as exc: raise HTTPException(409,f"Integrated procurement journal cannot post: {exc}") from exc
        db.flush();journal_id=journal.id;link_documents(db,order.company_id,"invoice",invoice.id,"journal_entry",journal.id,"posted_by")
    link_documents(db,order.company_id,"purchase_order",order.id,"invoice",invoice.id,"matched_to");complete_event(event,"invoice",invoice.id,f"match_status={match.status};journal_id={journal_id or ''}");db.commit()
    return invoice_view(invoice)|{"match_status":match.status,"quantity_variance":str(qty_var),"price_variance":str(price_var),"journal_id":journal_id,"replayed":False}


@router.get("/integration/trace")
def integration_trace(company_id:int,source_type:str,source_id:str,db:Session=Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    links=db.scalars(select(DocumentLink).where(DocumentLink.company_id==company_id,DocumentLink.source_type==source_type,DocumentLink.source_id==source_id)).all()
    return [{"source_type":x.source_type,"source_id":x.source_id,"target_type":x.target_type,"target_id":x.target_id,"relationship":x.relationship} for x in links]


@router.get("/integration/events")
def list_integration_events(company_id:int,status:str|None=None,db:Session=Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q=select(IntegrationEvent).where(IntegrationEvent.company_id==company_id)
    if status:q=q.where(IntegrationEvent.status==status)
    return [{"id":x.id,"process_type":x.process_type,"source_type":x.source_type,"source_id":x.source_id,"status":x.status,"result_type":x.result_type,"result_id":x.result_id,"details":x.details,"created_at":x.created_at,"completed_at":x.completed_at} for x in db.scalars(q.order_by(IntegrationEvent.created_at.desc())).all()]



def posted_account_rows(company_id:int,db:Session):
    q=(select(Account.id,Account.code,Account.name,Account.account_type,func.coalesce(func.sum(JournalLine.debit),0),func.coalesce(func.sum(JournalLine.credit),0))
       .join(JournalLine,JournalLine.account_id==Account.id).join(JournalEntry,JournalEntry.id==JournalLine.entry_id)
       .where(Account.company_id==company_id,JournalEntry.status.in_(["posted","reversed"]))
       .group_by(Account.id,Account.code,Account.name,Account.account_type).order_by(Account.code))
    return db.execute(q).all()


@router.get("/reports/income-statement")
def report_income_statement(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    from app.domain.reporting_rules import income_statement, natural_balance
    rows=posted_account_rows(company_id,db);summary=income_statement([(x.account_type,x[4],x[5]) for x in rows])
    detail=[{"code":x.code,"account":x.name,"account_type":x.account_type,"balance":str(natural_balance(x.account_type,x[4],x[5]))} for x in rows if x.account_type.lower() in {"revenue","income","expense","cost_of_goods_sold","cogs"}]
    return {k:str(v) for k,v in summary.items()}|{"detail":detail}


@router.get("/reports/balance-sheet")
def report_balance_sheet(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    from app.domain.reporting_rules import balance_sheet, natural_balance
    rows=posted_account_rows(company_id,db);summary=balance_sheet([(x.account_type,x[4],x[5]) for x in rows])
    detail=[{"code":x.code,"account":x.name,"account_type":x.account_type,"balance":str(natural_balance(x.account_type,x[4],x[5]))} for x in rows if x.account_type.lower() in {"asset","liability","equity"}]
    return {k:(str(v) if isinstance(v,Decimal) else v) for k,v in summary.items()}|{"detail":detail}


@router.get("/reports/kpis")
def report_kpis(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    from app.domain.reporting_rules import days_outstanding, percentage
    sales=db.scalar(select(func.coalesce(func.sum(Invoice.total_amount),0)).where(Invoice.company_id==company_id,Invoice.invoice_type=="ar",Invoice.status!="void")) or Decimal("0")
    receivables=db.scalar(select(func.coalesce(func.sum(Invoice.total_amount-Invoice.paid_amount),0)).where(Invoice.company_id==company_id,Invoice.invoice_type=="ar",Invoice.status.in_(["open","partially_paid"]))) or Decimal("0")
    purchases=db.scalar(select(func.coalesce(func.sum(Invoice.total_amount),0)).where(Invoice.company_id==company_id,Invoice.invoice_type=="ap",Invoice.status!="void")) or Decimal("0")
    payables=db.scalar(select(func.coalesce(func.sum(Invoice.total_amount-Invoice.paid_amount),0)).where(Invoice.company_id==company_id,Invoice.invoice_type=="ap",Invoice.status.in_(["open","partially_paid"]))) or Decimal("0")
    inventory_value=db.scalar(select(func.coalesce(func.sum(InventoryBalance.inventory_value),0)).where(InventoryBalance.company_id==company_id)) or Decimal("0")
    quotes=db.scalar(select(func.count(SalesQuote.id)).where(SalesQuote.company_id==company_id)) or 0
    converted=db.scalar(select(func.count(SalesQuote.id)).where(SalesQuote.company_id==company_id,SalesQuote.status=="converted")) or 0
    events=db.scalar(select(func.count(IntegrationEvent.id)).where(IntegrationEvent.company_id==company_id)) or 0
    completed=db.scalar(select(func.count(IntegrationEvent.id)).where(IntegrationEvent.company_id==company_id,IntegrationEvent.status=="completed")) or 0
    return {"sales":str(sales),"purchases":str(purchases),"receivables":str(receivables),"payables":str(payables),"inventory_value":str(inventory_value),"quote_conversion_percent":str(percentage(converted,quotes)),"integration_success_percent":str(percentage(completed,events)),"receivable_days":str(days_outstanding(receivables,sales,365)),"payable_days":str(days_outstanding(payables,purchases,365))}


@router.get("/reports/sales-performance")
def sales_performance(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    q=(select(Party.id,Party.name,func.count(Invoice.id),func.coalesce(func.sum(Invoice.total_amount),0),func.coalesce(func.sum(Invoice.total_amount-Invoice.paid_amount),0))
       .join(Invoice,Invoice.party_id==Party.id).where(Invoice.company_id==company_id,Invoice.invoice_type=="ar",Invoice.status!="void")
       .group_by(Party.id,Party.name).order_by(func.sum(Invoice.total_amount).desc()))
    return [{"customer_id":x[0],"customer":x[1],"invoice_count":x[2],"sales":str(x[3]),"outstanding":str(x[4])} for x in db.execute(q).all()]


@router.get("/reports/procurement-performance")
def procurement_performance(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    q=(select(Party.id,Party.name,func.count(PurchaseOrder.id),func.coalesce(func.sum(PurchaseOrder.total_amount),0))
       .join(PurchaseOrder,PurchaseOrder.supplier_id==Party.id).where(PurchaseOrder.company_id==company_id)
       .group_by(Party.id,Party.name).order_by(func.sum(PurchaseOrder.total_amount).desc()))
    return [{"supplier_id":x[0],"supplier":x[1],"order_count":x[2],"commitment":str(x[3])} for x in db.execute(q).all()]


@router.get("/reports/inventory-summary")
def inventory_summary(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    q=(select(Warehouse.id,Warehouse.name,func.count(InventoryBalance.item_id),func.coalesce(func.sum(InventoryBalance.on_hand_quantity),0),func.coalesce(func.sum(InventoryBalance.inventory_value),0))
       .join(InventoryBalance,InventoryBalance.warehouse_id==Warehouse.id).where(InventoryBalance.company_id==company_id)
       .group_by(Warehouse.id,Warehouse.name).order_by(Warehouse.name))
    return [{"warehouse_id":x[0],"warehouse":x[1],"item_count":x[2],"on_hand":str(x[3]),"inventory_value":str(x[4])} for x in db.execute(q).all()]


@router.get("/reports/integration-health")
def integration_health(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    q=(select(IntegrationEvent.process_type,IntegrationEvent.status,func.count(IntegrationEvent.id)).where(IntegrationEvent.company_id==company_id).group_by(IntegrationEvent.process_type,IntegrationEvent.status))
    return [{"process_type":x[0],"status":x[1],"count":x[2]} for x in db.execute(q).all()]


@router.post("/reports/saved")
def create_saved_report(data:SavedReportCreate,db:Session=Depends(get_db),principal=Depends(require_permission("reports:manage"))):
    from app.domain.reporting_rules import validate_report_parameters
    try:validate_report_parameters(data.report_type,data.parameters)
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    require_company_access(principal, data.company_id)
    owner=str(principal["sub"])
    obj=SavedReport(company_id=data.company_id,name=data.name,report_type=data.report_type,parameters_json=json.dumps(data.parameters,sort_keys=True),owner=owner,shared=data.shared)
    db.add(obj);db.commit();db.refresh(obj);return {"id":obj.id,"name":obj.name,"report_type":obj.report_type,"parameters":json.loads(obj.parameters_json),"owner":obj.owner,"shared":obj.shared}


@router.get("/reports/saved")
def list_saved_reports(company_id:int,owner:str|None=None,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    q=select(SavedReport).where(SavedReport.company_id==company_id,SavedReport.active.is_(True))
    if owner:q=q.where((SavedReport.owner==owner)|(SavedReport.shared.is_(True)))
    return [{"id":x.id,"name":x.name,"report_type":x.report_type,"parameters":json.loads(x.parameters_json),"owner":x.owner,"shared":x.shared,"schedule_cron":x.schedule_cron,"next_run_at":x.next_run_at,"delivery_email":x.delivery_email} for x in db.scalars(q.order_by(SavedReport.name)).all()]


def execute_report(db: Session, company_id: int, report_type: str, parameters: dict, principal: dict):
    """Run a saved/report-run definition against posted company data and return serialisable results.

    The caller (record_report_run) has already tenant-checked the principal;
    it is threaded through so the report endpoints' own checks pass with the
    same identity instead of a Depends default.
    """
    if report_type == "trial_balance":
        result = trial_balance(company_id, db, principal)
    elif report_type == "income_statement":
        result = report_income_statement(company_id, db, principal)
    elif report_type == "balance_sheet":
        result = report_balance_sheet(company_id, db, principal)
    elif report_type in {"ar_ageing", "ap_ageing"}:
        as_of = business_date()
        if parameters.get("as_of"):
            try: as_of = date.fromisoformat(str(parameters["as_of"]))
            except ValueError as exc: raise HTTPException(400, "as_of must be an ISO date") from exc
        result = ageing(company_id, "ar" if report_type == "ar_ageing" else "ap", as_of, db, principal)
    elif report_type == "sales_performance":
        result = sales_performance(company_id, db, principal)
    elif report_type == "procurement_performance":
        result = procurement_performance(company_id, db, principal)
    elif report_type == "inventory_summary":
        result = inventory_summary(company_id, db, principal)
    elif report_type == "integration_health":
        result = integration_health(company_id, db, principal)
    else:
        raise HTTPException(400, f"Unsupported report type: {report_type}")
    rows = result.get("detail") if isinstance(result, dict) else result
    return result, len(rows or [])


@router.post("/reports/run")
def record_report_run(data:ReportRunCreate,db:Session=Depends(get_db),principal=Depends(require_permission("reports:run"))):
    from app.domain.reporting_rules import validate_report_parameters
    try:validate_report_parameters(data.report_type,data.parameters)
    except ValueError as exc:raise HTTPException(400,str(exc)) from exc
    require_company_access(principal, data.company_id)
    result, row_count = execute_report(db, data.company_id, data.report_type, data.parameters, principal)
    obj=ReportRun(company_id=data.company_id,report_type=data.report_type,parameters_json=json.dumps(data.parameters,sort_keys=True),
                  generated_by=str(principal["sub"]),row_count=row_count,
                  result_json=json.dumps(result,default=str,sort_keys=True))
    db.add(obj);db.commit();db.refresh(obj)
    return {"id":obj.id,"report_type":obj.report_type,"status":obj.status,"generated_at":obj.generated_at,
            "row_count":obj.row_count,"generated_by":obj.generated_by,"data":result}


def _report_run_view(obj):
    try: parameters = json.loads(obj.parameters_json or "{}")
    except (TypeError, ValueError): parameters = {}
    result = None
    if obj.result_json:
        try: result = json.loads(obj.result_json)
        except (TypeError, ValueError): result = obj.result_json
    return {"id": obj.id, "company_id": obj.company_id, "saved_report_id": obj.saved_report_id,
            "report_type": obj.report_type, "parameters": parameters, "status": obj.status,
            "row_count": obj.row_count, "generated_by": obj.generated_by, "generated_at": obj.generated_at,
            "result": result, "delivery_status": obj.delivery_status, "delivered_at": obj.delivered_at}


@router.get("/reports/runs")
def list_report_runs(company_id: int, saved_report_id: int | None = None, report_type: str | None = None,
                     limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db),
                     principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    q = select(ReportRun).where(ReportRun.company_id == company_id)
    if saved_report_id: q = q.where(ReportRun.saved_report_id == saved_report_id)
    if report_type: q = q.where(ReportRun.report_type == report_type)
    q = q.order_by(ReportRun.generated_at.desc(), ReportRun.id.desc()).limit(limit)
    return [_report_run_view(x) for x in db.scalars(q).all()]


@router.get("/saved-reports/{report_id}/runs")
def list_saved_report_runs(report_id: int, limit: int = Query(default=50, ge=1, le=200),
                           db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    saved = entity_for_company(db, SavedReport, report_id, principal, "Saved report")
    q = (select(ReportRun).where(ReportRun.company_id == saved.company_id,
                                 ReportRun.saved_report_id == saved.id)
         .order_by(ReportRun.generated_at.desc(), ReportRun.id.desc()).limit(limit))
    return [_report_run_view(x) for x in db.scalars(q).all()]


@router.get("/reports/export/trial-balance.csv")
def export_trial_balance(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    from app.domain.reporting_rules import render_csv
    data=trial_balance(company_id,db,principal);csv=render_csv(["Code","Account","Debit","Credit","Balance"],[[x["code"],x["account"],x["debit"],x["credit"],x["balance"]] for x in data])
    return {"filename":f"trial-balance-{company_id}.csv","content_type":"text/csv","content":csv}


@router.get("/reports/data-quality")
def data_quality(company_id:int,db:Session=Depends(get_db), principal=Depends(require_permission("reports:view"))):
    require_company_access(principal, company_id)
    findings=[]
    accounts_without_activity=db.scalars(select(Account).where(Account.company_id==company_id,~Account.id.in_(select(JournalLine.account_id)))).all()
    for x in accounts_without_activity:findings.append({"severity":"info","finding_type":"inactive_account","entity_type":"account","entity_id":str(x.id),"description":f"Account {x.code} has no journal activity"})
    incomplete_profiles=db.scalars(select(PostingProfile).where(PostingProfile.company_id==company_id)).all()
    for x in incomplete_profiles:
        required=[x.receivable_account_id,x.revenue_account_id,x.inventory_account_id,x.cogs_account_id] if x.profile_type=="sales" else [x.payable_account_id,x.inventory_account_id or x.expense_account_id]
        if not all(required):findings.append({"severity":"warning","finding_type":"incomplete_posting_profile","entity_type":"posting_profile","entity_id":str(x.id),"description":f"{x.profile_type.title()} posting profile is incomplete"})
    exceptions=db.scalars(select(IntegrationEvent).where(IntegrationEvent.company_id==company_id,IntegrationEvent.status!="completed")).all()
    for x in exceptions:findings.append({"severity":"error","finding_type":"integration_exception","entity_type":"integration_event","entity_id":str(x.id),"description":f"{x.process_type} event is {x.status}"})
    return findings


@router.get("/health/live")
def live_health():
    return {"status":"alive","product":"PeaOps","version":"0.8.2"}


@router.get("/health/ready")
def ready_health(db:Session=Depends(get_db)):
    try:
        db.execute(select(func.count(Company.id))).scalar()
        return {"status":"ready","database":"ok","version":"0.8.2"}
    except Exception as exc:
        raise HTTPException(503,"Database readiness check failed") from exc


@router.get("/notifications")
def list_notifications(company_id: int, user_id: int | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Notification).where(Notification.company_id == company_id)
    if user_id is not None:
        q = q.where(Notification.user_id == user_id)
    return db.scalars(q.order_by(Notification.created_at.desc())).all()

@router.post("/notifications")
def create_notification(company_id: int, title: str, body: str = "", user_id: int | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, company_id)
    if user_id is not None:
        recipient = db.get(User, user_id)
        if not recipient or recipient.company_id != company_id: raise HTTPException(404, "User not found for company")
    n = Notification(company_id=company_id, user_id=user_id, title=title, body=body)
    db.add(n); db.commit(); db.refresh(n)
    return n

@router.get("/attachments")
def list_attachments(company_id: int, entity_type: str | None = None, entity_id: str | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Attachment).where(Attachment.company_id == company_id)
    if entity_type:
        q = q.where(Attachment.entity_type == entity_type)
    if entity_id:
        q = q.where(Attachment.entity_id == entity_id)
    return db.scalars(q.order_by(Attachment.uploaded_at.desc())).all()

@router.post("/attachments")
def create_attachment(company_id: int, entity_type: str, entity_id: str, filename: str, file_path: str, content_type: str = "application/octet-stream", uploaded_by: str = "system", db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, company_id)
    a = Attachment(company_id=company_id, entity_type=entity_type, entity_id=entity_id, filename=filename, file_path=file_path, content_type=content_type, uploaded_by=uploaded_by)
    db.add(a); db.commit(); db.refresh(a)
    return a

@router.get("/invoices/export.csv")
def export_invoices_csv(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    import csv
    import io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "number", "invoice_type", "party_id", "invoice_date", "due_date", "total_amount", "paid_amount", "status"])
    for inv in db.scalars(select(Invoice).where(Invoice.company_id == company_id)).all():
        w.writerow([inv.id, inv.number, inv.invoice_type, inv.party_id, inv.invoice_date, inv.due_date, inv.total_amount, inv.paid_amount, inv.status])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=invoices.csv"})

@router.get("/bank-reconciliations")
def list_bank_reconciliations(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(BankReconciliation).where(BankReconciliation.company_id == company_id).order_by(BankReconciliation.statement_date.desc())).all()

@router.post("/bank-reconciliations")
def create_bank_reconciliation(company_id: int, bank_account_id: int, statement_date: date, opening_balance: Decimal = Decimal("0"), closing_balance: Decimal = Decimal("0"), notes: str = "", db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, company_id)
    bank = db.get(BankAccount, bank_account_id)
    if not bank or bank.company_id != company_id: raise HTTPException(404, "Bank account not found for company")
    r = BankReconciliation(company_id=company_id, bank_account_id=bank_account_id, statement_date=statement_date, opening_balance=opening_balance, closing_balance=closing_balance, notes=notes)
    db.add(r); db.commit(); db.refresh(r)
    return r

@router.get("/fixed-assets")
def list_fixed_assets(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(FixedAsset).where(FixedAsset.company_id == company_id).order_by(FixedAsset.code)).all()

@router.post("/fixed-assets")
def create_fixed_asset(company_id: int, code: str, name: str, purchase_date: date, cost: Decimal, useful_life_months: int = 60, salvage_value: Decimal = Decimal("0"), category: str = "", db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, company_id)
    a = FixedAsset(company_id=company_id, code=code, name=name, purchase_date=purchase_date, cost=cost, useful_life_months=useful_life_months, salvage_value=salvage_value, category=category)
    db.add(a); db.commit(); db.refresh(a)
    return a

# NOTE: depreciation lives only at POST /finance/fixed-assets/{id}/depreciate
# (GL-posting, capped, idempotent). The legacy record-only depreciate route
# was removed in Phase 2B so accumulated depreciation cannot diverge from GL.

DEFAULT_PIPELINE_STAGES = [
    ("prospecting", "Prospecting", 10, False, False),
    ("qualified", "Qualified", 25, False, False),
    ("proposal", "Proposal", 50, False, False),
    ("negotiation", "Negotiation", 75, False, False),
    ("won", "Won", 100, True, False),
    ("lost", "Lost", 0, False, True),
]


def _seed_default_pipeline_stages(db: Session, company_id: int) -> None:
    if db.query(PipelineStage).filter(PipelineStage.company_id == company_id).first():
        return
    for idx, (code, name, probability, is_won, is_lost) in enumerate(DEFAULT_PIPELINE_STAGES, start=1):
        db.add(PipelineStage(company_id=company_id, code=code, name=name, sort_order=idx,
                             default_probability=probability, is_won=is_won, is_lost=is_lost))


def _resolve_opportunity_stage(db: Session, company_id: int, stage: str | None,
                               probability: int | None, pipeline_stage_id: int | None):
    """Resolve (stage_code, probability, pipeline_stage_id) for an opportunity.

    An explicit pipeline stage supplies defaults; an explicit stage code is
    linked back to the company's stage with that code when one exists.
    """
    stage_obj = None
    if pipeline_stage_id is not None:
        stage_obj = db.get(PipelineStage, pipeline_stage_id)
        if not stage_obj or stage_obj.company_id != company_id:
            raise HTTPException(404, "Pipeline stage not found for company")
    elif stage:
        stage_obj = db.scalar(select(PipelineStage).where(
            PipelineStage.company_id == company_id, PipelineStage.code == stage))
    resolved_stage = stage or (stage_obj.code if stage_obj else "prospecting")
    resolved_probability = probability if probability is not None else (
        stage_obj.default_probability if stage_obj else 10)
    if not 0 <= int(resolved_probability) <= 100:
        raise HTTPException(400, "Probability must be between 0 and 100")
    return resolved_stage, int(resolved_probability), (stage_obj.id if stage_obj else pipeline_stage_id)


@router.get("/leads")
def list_leads(company_id: int, db: Session = Depends(get_db),
               principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(Lead).where(Lead.company_id == company_id).order_by(Lead.created_at.desc())).all()

@router.post("/leads")
def create_lead(company_id: int, name: str, email: str | None = None, phone: str | None = None, source: str = "", owner: str = "system", db: Session = Depends(get_db),
                principal=Depends(require_permission("sales:write"))):
    require_company_access(principal, company_id)
    lead = Lead(company_id=company_id, name=name, email=email, phone=phone, source=source, owner=owner)
    db.add(lead); db.commit(); db.refresh(lead)
    return lead

@router.post("/leads/{lead_id}/convert")
def convert_lead(lead_id: int, party_type: str = "customer", db: Session = Depends(get_db),
                 principal=Depends(require_permission("sales:write"))):
    """Convert a lead into a party (customer/supplier). Idempotent: the party
    code is derived from the lead id, so re-converting returns the same party."""
    if party_type not in {"customer", "supplier"}:
        raise HTTPException(400, "party_type must be customer or supplier")
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(404, "Lead not found")
    require_company_access(principal, lead.company_id)
    code = f"L{lead.id}"[:30]
    party = db.scalar(select(Party).where(Party.company_id == lead.company_id, Party.code == code))
    already = party is not None
    if not party:
        party = Party(company_id=lead.company_id, party_type=party_type, code=code, name=lead.name)
        db.add(party); db.flush()
    if lead.status != "converted":
        lead.status = "converted"
    db.commit(); db.refresh(party)
    return {"id": party.id, "company_id": party.company_id, "party_type": party.party_type,
            "code": party.code, "name": party.name, "gstin": party.gstin, "address": party.address,
            "credit_limit": str(party.credit_limit), "active": party.active,
            "lead_id": lead.id, "already_converted": already}

@router.get("/opportunities")
def list_opportunities(company_id: int, db: Session = Depends(get_db),
                       principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(Opportunity).where(Opportunity.company_id == company_id).order_by(Opportunity.created_at.desc())).all()

@router.post("/opportunities")
def create_opportunity(company_id: int, title: str, amount: Decimal = Decimal("0"), stage: str | None = None, probability: int | None = None, customer_id: int | None = None,
                       pipeline_stage_id: int | None = None, expected_close: date | None = None, db: Session = Depends(get_db),
                       principal=Depends(require_permission("sales:write"))):
    require_company_access(principal, company_id)
    if customer_id is not None:
        customer = db.get(Party, customer_id)
        if not customer or customer.company_id != company_id:
            raise HTTPException(404, "Customer not found for company")
    resolved_stage, resolved_probability, resolved_stage_id = _resolve_opportunity_stage(
        db, company_id, stage, probability, pipeline_stage_id)
    o = Opportunity(company_id=company_id, title=title, amount=amount, stage=resolved_stage,
                    probability=resolved_probability, pipeline_stage_id=resolved_stage_id,
                    customer_id=customer_id, expected_close=expected_close)
    db.add(o); db.commit(); db.refresh(o)
    return o

@router.patch("/opportunities/{opp_id}")
def update_opportunity(opp_id: int, stage: str | None = None, probability: int | None = None,
                       pipeline_stage_id: int | None = None, amount: Decimal | None = None,
                       title: str | None = None, expected_close: date | None = None,
                       db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    opp = db.get(Opportunity, opp_id)
    if not opp:
        raise HTTPException(404, "Opportunity not found")
    require_company_access(principal, opp.company_id)
    if pipeline_stage_id is not None or stage is not None or probability is not None:
        resolved_stage, resolved_probability, resolved_stage_id = _resolve_opportunity_stage(
            db, opp.company_id, stage, probability, pipeline_stage_id)
        opp.stage = resolved_stage; opp.probability = resolved_probability; opp.pipeline_stage_id = resolved_stage_id
    if amount is not None: opp.amount = amount
    if title is not None: opp.title = title
    if expected_close is not None: opp.expected_close = expected_close
    db.commit(); db.refresh(opp)
    return opp


@router.get("/pipeline-stages")
def list_pipeline_stages(company_id: int = Query(...), db: Session = Depends(get_db),
                         principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(PipelineStage).where(PipelineStage.company_id == company_id).order_by(PipelineStage.sort_order, PipelineStage.id)).all()


@router.post("/pipeline-stages")
def create_pipeline_stage(company_id: int, code: str, name: str, sort_order: int = 1, default_probability: int = 10,
                           is_won: bool = False, is_lost: bool = False, db: Session = Depends(get_db),
                           principal=Depends(require_permission("sales:write"))):
    require_company_access(principal, company_id)
    ps = PipelineStage(company_id=company_id, code=code, name=name, sort_order=sort_order,
                       default_probability=default_probability, is_won=is_won, is_lost=is_lost)
    db.add(ps); db.commit(); db.refresh(ps)
    return ps


@router.post("/tasks")
def create_task(company_id: int, title: str, description: str = "", lead_id: int | None = None,
                opportunity_id: int | None = None, due_date: date | None = None, estimated_hours: int = 0,
                status: str = "open", assigned_to: str = "system",
                completed_at: datetime | None = None, db: Session = Depends(get_db),
                principal=Depends(require_permission("data:write"))):
    require_company_access(principal, company_id)
    if lead_id is not None:
        lead = db.get(Lead, lead_id)
        if not lead or lead.company_id != company_id:
            raise HTTPException(404, "Lead not found for company")
    if opportunity_id is not None:
        opportunity = db.get(Opportunity, opportunity_id)
        if not opportunity or opportunity.company_id != company_id:
            raise HTTPException(404, "Opportunity not found for company")
    t = Task(company_id=company_id, lead_id=lead_id, opportunity_id=opportunity_id, title=title,
              description=description, due_date=due_date, estimated_hours=estimated_hours,
              status=status, assigned_to=assigned_to, completed_at=completed_at)
    db.add(t); db.commit(); db.refresh(t)
    return t


@router.get("/tasks")
def list_tasks(company_id: int = Query(...), status: str | None = None, db: Session = Depends(get_db),
               principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Task).where(Task.company_id == company_id)
    if status:
        q = q.where(Task.status == status)
    return db.scalars(q.order_by(Task.due_date, Task.id)).all()


@router.post("/auth/login")
def login(data:LoginRequest,db:Session=Depends(get_db)):
    user=db.scalar(select(User).where(User.company_id==data.company_id,User.username==data.username))
    now=utcnow()
    if not user or not user.active or (user.locked_until and user.locked_until>now) or not verify_password(data.password,user.password_hash):
        if user:
            user.failed_login_count+=1
            if user.failed_login_count>=5:user.locked_until=now+timedelta(minutes=15)
        # Recording the denied attempt must never mask the 401: for an unknown
        # company_id the security_events FK would otherwise turn this into a 500.
        try:
            db.add(SecurityEvent(company_id=data.company_id,event_type="login",username=data.username,outcome="denied",details="invalid credentials or locked account"));db.commit()
        except Exception:
            db.rollback()
        raise HTTPException(401,"Invalid credentials or account unavailable")
    if user.mfa_enabled and (not data.mfa_code or not user.mfa_secret or not verify_totp(decrypt_secret(user.mfa_secret), data.mfa_code)):
        # Failed MFA attempts count toward the same lockout as bad passwords.
        user.failed_login_count+=1
        if user.failed_login_count>=5:user.locked_until=now+timedelta(minutes=15)
        db.add(SecurityEvent(company_id=user.company_id,event_type="login",username=user.username,outcome="denied",details="mfa_failed"));db.commit()
        raise HTTPException(401,"MFA code required" if not data.mfa_code else "Invalid MFA code")
    user.failed_login_count=0;user.locked_until=None;user.last_login_at=now
    permissions=permissions_for_user(db,user.id)
    token=create_access_token(str(user.id),user.company_id,permissions,settings.secret_key,settings.access_token_minutes*60)
    refresh=create_refresh_token();payload=decode_access_token(token,settings.secret_key)
    db.add(AuthSession(user_id=user.id,token_id=payload["jti"],refresh_token_hash=hash_refresh_token(refresh),expires_at=now+timedelta(days=settings.refresh_token_days)))
    db.add(SecurityEvent(company_id=user.company_id,event_type="login",username=user.username,outcome="success"));db.commit()
    return {"access_token":token,"refresh_token":refresh,"token_type":"bearer","expires_in":settings.access_token_minutes*60,"permissions":permissions,"must_change_password":user.must_change_password}

# ---- MFA (TOTP) support ----
def _mfa_user(db: Session, principal: dict, company_id: int | None = None) -> User:
    try:
        user_id = int(principal["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(401, "Authentication required") from exc
    user = db.get(User, user_id)
    if not user or not user.active:
        raise HTTPException(404, "User not found or inactive")
    if company_id is not None and not is_wildcard(principal) and user.company_id != int(company_id):
        raise HTTPException(403, "Cross-company MFA operation denied")
    return user


@router.get("/auth/mfa/setup")
def setup_mfa(company_id: int | None = None, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    """Generate a *pending* secret for the authenticated user; MFA stays disabled until verify succeeds."""
    user = _mfa_user(db, principal, company_id)
    if user.mfa_enabled:
        raise HTTPException(409, "MFA is already enabled; reset it before enrolling again")
    secret = generate_secret()
    user.mfa_secret = encrypt_secret(secret)
    db.add(SecurityEvent(company_id=user.company_id, event_type="mfa_setup", username=user.username,
                         outcome="success", details="pending verification"))
    db.commit(); db.refresh(user)
    return {"message": "MFA secret generated", "secret": secret, "enabled": False}


@router.post("/auth/mfa/verify")
def verify_mfa(company_id: int | None = None, code: str = Query(...), db: Session = Depends(get_db),
               principal=Depends(require_permission("data:write"))):
    user = _mfa_user(db, principal, company_id)
    if not user.mfa_secret or user.mfa_enabled:
        raise HTTPException(400, "No pending MFA setup for this account")
    if not verify_totp(decrypt_secret(user.mfa_secret), code):
        raise HTTPException(401, "Invalid TOTP code")
    user.mfa_enabled = True
    user.failed_login_count = 0; user.locked_until = None; user.last_login_at = utcnow()
    db.add(SecurityEvent(company_id=user.company_id, event_type="mfa_verify", username=user.username,
                         outcome="success", details="MFA verified"))
    db.commit(); db.refresh(user)
    return {"message": "MFA verified"}


@router.post("/auth/mfa/reset")
def reset_mfa(company_id: int | None = None, refresh_token: str | None = None, current_password: str | None = None, db: Session = Depends(get_db),
              principal=Depends(require_permission("data:write"))):
    """Disable MFA for the authenticated user and revoke the sessions bound to that account.

    Requires re-authentication — a valid refresh token for this account or the
    account password — so a stolen access token alone cannot disable MFA.
    """
    user = _mfa_user(db, principal, company_id)
    if refresh_token:
        session = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == hash_refresh_token(refresh_token)))
        if not session or session.user_id != user.id or session.revoked_at or session.expires_at <= utcnow():
            raise HTTPException(401, "Refresh token unavailable")
    elif current_password is not None:
        if not verify_password(current_password, user.password_hash):
            raise HTTPException(401, "Current password incorrect")
    else:
        raise HTTPException(401, "MFA reset requires a valid refresh token or the account password")
    user.mfa_secret = None; user.mfa_enabled = False
    for session in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))).all():
        session.revoked_at = utcnow()
    db.add(SecurityEvent(company_id=user.company_id, event_type="mfa_reset", username=user.username,
                         outcome="success", details="MFA disabled"))
    db.commit(); db.refresh(user)
    return {"message": "MFA reset"}

@router.get("/admin/users")
def list_users(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("admin:users"))):
    require_company_access(principal, company_id)
    q = select(User).where(User.company_id == company_id).order_by(User.username)
    return [{"id": x.id, "username": x.username, "display_name": x.display_name, "active": x.active, "company_id": x.company_id}
            for x in db.scalars(q).all()]


@router.post("/admin/users")
def create_user(data:UserCreate,db:Session=Depends(get_db),principal=Depends(require_permission("admin:users"))):
    require_company_access(principal, data.company_id)
    obj=User(company_id=data.company_id,username=data.username.strip().lower(),display_name=data.display_name,password_hash=hash_password(data.password),must_change_password=True)
    db.add(obj);db.flush();db.add(SecurityEvent(company_id=data.company_id,event_type="user_create",username=obj.username,outcome="success",details=f"actor={principal['sub']}"));db.commit();db.refresh(obj)
    return {"id":obj.id,"username":obj.username,"display_name":obj.display_name,"active":obj.active}


@router.get("/admin/roles")
def list_roles(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("admin:roles"))):
    require_company_access(principal, company_id)
    roles = db.scalars(select(Role).where(Role.company_id == company_id).order_by(Role.code)).all()
    rows = []
    for role in roles:
        permissions = db.scalars(select(RolePermission.permission).where(RolePermission.role_id == role.id)).all()
        rows.append({"id": role.id, "code": role.code, "name": role.name, "company_id": role.company_id,
                     "permissions": permissions})
    return rows


@router.post("/admin/roles")
def create_role(data:RoleCreate,db:Session=Depends(get_db),principal=Depends(require_permission("admin:roles"))):
    require_company_access(principal, data.company_id)
    obj_permissions=normalize_permissions(data.permissions)
    try: validate_role_permissions(obj_permissions,actor_permissions=set(principal.get('permissions',[])))
    except PermissionError as exc: raise HTTPException(403,str(exc)) from exc
    except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    obj=Role(company_id=data.company_id,code=data.code.strip().lower(),name=data.name);db.add(obj);db.flush()
    db.add_all([RolePermission(role_id=obj.id,permission=x) for x in obj_permissions]);db.add(SecurityEvent(company_id=data.company_id,event_type="role_create",username=str(principal['sub']),outcome="success",details=obj.code));db.commit();db.refresh(obj)
    return {"id":obj.id,"code":obj.code,"name":obj.name,"permissions":obj_permissions}


@router.post("/admin/users/{user_id}/roles")
def assign_user_role(user_id:int,data:UserRoleAssignment,db:Session=Depends(get_db),principal=Depends(require_permission("admin:roles"))):
    user=db.get(User,user_id);role=db.get(Role,data.role_id)
    if not user or not role:raise HTTPException(404,"User or role not found")
    if user.company_id!=role.company_id:raise HTTPException(403,"Cross-company role assignment denied")
    require_company_access(principal, user.company_id)
    role_permissions=db.scalars(select(RolePermission.permission).where(RolePermission.role_id==role.id)).all()
    try: validate_role_permissions(role_permissions,actor_permissions=set(principal.get('permissions',[])))
    except PermissionError as exc: raise HTTPException(403,str(exc)) from exc
    except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    require_approved_action(db, data.approval_id, user.company_id, "user", user.id, "role_assignment")
    db.add(UserRole(user_id=user.id,role_id=role.id));db.add(SecurityEvent(company_id=user.company_id,event_type="role_assign",username=user.username,outcome="success",details=role.code));db.commit()
    return {"user_id":user.id,"role_id":role.id,"assigned":True}


@router.post("/auth/refresh")
def refresh_access(data:RefreshRequest,db:Session=Depends(get_db)):
    now=utcnow()
    session=db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash==hash_refresh_token(data.refresh_token)))
    if not session or session.revoked_at or session.expires_at<=now:raise HTTPException(401,"Refresh session unavailable")
    user=db.get(User,session.user_id)
    if not user or not user.active:raise HTTPException(401,"User unavailable")
    # Rotate: the presented refresh token is single-use and its old access session is revoked.
    session.revoked_at=now
    permissions=permissions_for_user(db,user.id)
    token=create_access_token(str(user.id),user.company_id,permissions,settings.secret_key,settings.access_token_minutes*60)
    refresh=create_refresh_token(); payload=decode_access_token(token,settings.secret_key)
    db.add(AuthSession(user_id=user.id,token_id=payload["jti"],refresh_token_hash=hash_refresh_token(refresh),
                       expires_at=now+timedelta(days=settings.refresh_token_days)))
    db.commit()
    return {"access_token":token,"refresh_token":refresh,"token_type":"bearer",
            "expires_in":settings.access_token_minutes*60,"permissions":permissions}


def _user_accessible_companies(db: Session, user: User):
    home_company_id = user.company_id
    member_groups = [gm.group_id for gm in db.scalars(select(GroupMember).where(GroupMember.user_id == user.id)).all()]
    if not member_groups:
        return [db.get(Company, home_company_id)]
    company_ids = db.scalars(select(GroupCompany.company_id).where(GroupCompany.group_id.in_(member_groups))).all()
    accessible = []
    seen = set()
    for cid in [home_company_id, *company_ids]:
        if cid in seen: continue
        seen.add(cid)
        c = db.get(Company, cid)
        if c and c.active:
            matched_user = db.scalar(select(User).where(User.company_id == cid, User.username == user.username, User.active.is_(True)))
            if matched_user:
                accessible.append(c)
    return accessible

@router.get("/me/companies")
def me_companies(request: Request, db: Session = Depends(get_db)):
    authz = request.headers.get('authorization', '')
    token = authz[7:] if authz.startswith('Bearer ') else None
    if not token: raise HTTPException(401, 'Authentication required')
    payload = principal_from_token(db, token)
    me = db.get(User, int(payload["sub"])) if str(payload["sub"]).isdigit() else None
    if not me or not me.active: raise HTTPException(401, 'User unavailable')
    return [{'id': c.id, 'code': c.code, 'name': c.name, 'base_currency': c.base_currency} for c in _user_accessible_companies(db, me)]

class ProvisionCompanyRequest(BaseModel):
    code: str = Field(min_length=2, max_length=20)
    name: str = Field(min_length=2, max_length=160)
    base_currency: str = Field(default="INR", min_length=3, max_length=3)
    admin_username: str = Field(default="admin", max_length=120)
    admin_display_name: str = Field(default="Company Administrator", max_length=160)

@router.post("/admin/companies/provision")
def provision_company(data: ProvisionCompanyRequest, db: Session = Depends(get_db), principal=Depends(require_permission("super_admin:*"))):
    import secrets

    from app.security.rules import hash_password
    code = data.code.strip().upper()
    if db.scalar(select(Company).where(Company.code == code)):
        raise HTTPException(409, "Company code already exists")
    c = Company(code=code, name=data.name.strip(), base_currency=data.base_currency.upper())
    db.add(c); db.flush()
    # Chart of accounts
    account_ids = {}
    default_accounts = [("1000","Cash & Bank","asset"),("1100","Accounts Receivable","asset"),("1200","Inventory","asset"),("1500","Fixed Assets","asset"),("1550","Accumulated Depreciation","asset"),("2000","Accounts Payable","liability"),("2100","Taxes Payable","liability"),("3000","Owner's Equity","equity"),("4000","Sales Revenue","revenue"),("4100","Sales Returns","revenue"),("5000","Cost of Goods Sold","expense"),("6000","Operating Expenses","expense"),("7000","Depreciation","expense"),("8000","Interest & Finance Costs","expense"),("8100","FX Gain","revenue"),("8200","FX Loss","expense"),("9000","Bank Clearing","asset")]
    for code2, name_, atype in default_accounts:
        a = Account(company_id=c.id, code=code2, name=name_, account_type=atype)
        db.add(a); db.flush(); account_ids[code2] = a.id
    # Posting profiles
    db.add(PostingProfile(company_id=c.id, profile_type="sales", receivable_account_id=account_ids["1100"], revenue_account_id=account_ids["4000"], sales_returns_account_id=account_ids["4100"], inventory_account_id=account_ids["1200"], cogs_account_id=account_ids["5000"], asset_account_id=account_ids["1500"], accumulated_depreciation_account_id=account_ids["1550"], depreciation_expense_account_id=account_ids["7000"], clearing_account_id=account_ids["9000"], fx_gain_account_id=account_ids["8100"], fx_loss_account_id=account_ids["8200"]))
    db.add(PostingProfile(company_id=c.id, profile_type="procurement", payable_account_id=account_ids["2000"], inventory_account_id=account_ids["1200"], expense_account_id=account_ids["6000"], clearing_account_id=account_ids["9000"], asset_account_id=account_ids["1500"], accumulated_depreciation_account_id=account_ids["1550"], depreciation_expense_account_id=account_ids["7000"], fx_gain_account_id=account_ids["8100"], fx_loss_account_id=account_ids["8200"]))
    # Fiscal periods: close previous month, current open, next open
    today = business_date()
    def _add_months(d: date, months: int) -> date:
        m = d.month + months
        y = d.year + (m - 1) // 12
        m = ((m - 1) % 12) + 1
        return d.replace(year=y, month=m, day=1)
    def _end_of_month(d: date) -> date:
        nxt = _add_months(d, 1)
        return nxt - timedelta(days=1)
    for delta in (-1, 0, 1):
        first = _add_months(date(today.year, today.month, 1), delta)
        code_ = f"FY{first.strftime('%y-%m')}"
        status = "closed" if delta == -1 else "open"
        db.add(FiscalPeriod(company_id=c.id, code=code_, name=first.strftime("%b %Y"), start_date=first, end_date=_end_of_month(first), status=status))
    # Warehouse
    db.add(Warehouse(company_id=c.id, code="MAIN", name="Main warehouse"))
    # Number sequences
    for doc, prefix in [("ar_invoice","INV"),("ap_invoice","PINV"),("sales_quote","SQ"),("sales_order","SO"),("purchase_request","PR"),("rfq","RFQ"),("supplier_quote","SUP"),("purchase_order","PO"),("goods_receipt","GRN"),("stock_transfer","ST"),("receipt","RCT"),("payment","PMT"),("sales_delivery","DN"),("service_ticket","TKT")]:
        db.add(NumberSequence(company_id=c.id, document_type=doc, prefix=prefix, next_number=1, padding=5))
    # Default CRM pipeline stages
    _seed_default_pipeline_stages(db, c.id)
    # Admin role + admin user
    role = Role(company_id=c.id, code="company_admin", name="Company Administrator", system_role=True)
    db.add(role); db.flush()
    db.add(RolePermission(role_id=role.id, permission="admin:*"))
    password = secrets.token_urlsafe(10) + "!Aa9"
    user = User(company_id=c.id, username=data.admin_username or "admin", display_name=data.admin_display_name, password_hash=hash_password(password), must_change_password=True)
    db.add(user); db.flush()
    db.add(UserRole(user_id=user.id, role_id=role.id))
    audit(db, "provision", "company", c.id, code, actor=str(principal["sub"]), company_id=c.id)
    db.commit()
    return {"id": c.id, "code": c.code, "name": c.name, "base_currency": c.base_currency, "admin_user_id": user.id, "admin_username": user.username, "admin_password": password, "admin_must_change": True}

class SwitchCompanyRequest(BaseModel):
    company_id: int

@router.post("/auth/switch-company")
def switch_company(data: SwitchCompanyRequest, request: Request, db: Session = Depends(get_db)):
    authz = request.headers.get('authorization', '')
    token = authz[7:] if authz.startswith('Bearer ') else None
    if not token: raise HTTPException(401, 'Authentication required')
    payload = principal_from_token(db, token)
    current_user = db.get(User, int(payload["sub"])) if str(payload["sub"]).isdigit() else None
    if not current_user or not current_user.active: raise HTTPException(401, 'User unavailable')
    target = db.get(Company, data.company_id)
    if not target or not target.active: raise HTTPException(404, 'Company not found or inactive')
    accessible_ids = {c.id for c in _user_accessible_companies(db, current_user)}
    if target.id not in accessible_ids: raise HTTPException(403, 'You do not have access to that company')
    target_user = db.scalar(select(User).where(User.company_id == target.id, User.username == current_user.username, User.active.is_(True)))
    if not target_user: raise HTTPException(403, 'No matching account in target company')
    permissions = permissions_for_user(db, target_user.id)
    # Switching company ends the previous company's session.
    old_session = db.scalar(select(AuthSession).where(AuthSession.token_id == payload.get("jti")))
    if old_session and not old_session.revoked_at:
        old_session.revoked_at = utcnow()
    token_out = create_access_token(str(target_user.id), target.id, permissions, settings.secret_key, settings.access_token_minutes * 60)
    refresh = create_refresh_token(); refresh_payload = decode_access_token(token_out, settings.secret_key)
    db.add(AuthSession(user_id=target_user.id, token_id=refresh_payload["jti"], refresh_token_hash=hash_refresh_token(refresh), expires_at=utcnow() + timedelta(days=settings.refresh_token_days))); db.commit()
    return {"access_token": token_out, "refresh_token": refresh, "token_type": "bearer", "expires_in": settings.access_token_minutes * 60, "permissions": permissions, "company_id": target.id, "company_name": target.name, "must_change_password": target_user.must_change_password}

@router.post("/auth/logout")
def logout(data: LogoutRequest, db: Session = Depends(get_db)):
    session = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == hash_refresh_token(data.refresh_token)))
    if session and not session.revoked_at:
        session.revoked_at = utcnow(); db.commit()
    return {"revoked": bool(session)}

@router.get("/dsr/export")
def dsr_export(company_id: int, username: str, db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    user = db.scalar(select(User).where(User.company_id == company_id, User.username == username))
    if not user: raise HTTPException(404, "User not found")
    invoices = db.scalars(select(Invoice).where(Invoice.company_id == company_id)).all()
    sales_orders = db.scalars(select(SalesOrder).where(SalesOrder.company_id == company_id)).all()
    return {
        "user": {"id": user.id, "username": user.username, "display_name": user.display_name, "company_id": user.company_id, "active": user.active, "last_login_at": user.last_login_at},
        "invoices": [{"id": i.id, "number": i.number, "total_amount": str(i.total_amount), "status": i.status} for i in invoices[:50]],
        "sales_orders": [{"id": o.id, "number": o.number, "status": o.status} for o in sales_orders[:50]],
    }

@router.post("/dsr/delete")
def dsr_delete(company_id: int, username: str, db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    user = db.scalar(select(User).where(User.company_id == company_id, User.username == username))
    if not user: raise HTTPException(404, "User not found")
    if user.username == "admin": raise HTTPException(409, "Cannot dsr-delete the system admin")
    user.active = False
    user.locked_until = utcnow() + timedelta(days=36500)
    for session in db.scalars(select(AuthSession).where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))).all():
        session.revoked_at = utcnow()
    db.add(SecurityEvent(company_id=company_id, event_type="dsr_delete", username=username, outcome="success", details="user disabled and locked"))
    db.commit()
    return {"deleted": True, "username": username}

@router.post("/admin/bulk-import")
def bulk_import(company_id: int, entity: str, csv_text: str | dict = Body(...), db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    # The web UI posts a JSON object {"entity": ..., "csv_text": ...}; API
    # clients historically posted the raw CSV string. Accept both.
    if isinstance(csv_text, dict):
        entity = str(csv_text.get("entity") or entity)
        csv_text = str(csv_text.get("csv_text") or "")
    supported_entities = {"items", "parties"}
    if entity not in supported_entities:
        raise HTTPException(400, f"Unsupported entity {entity}: only items and parties can be imported")
    import csv
    reader = list(csv.DictReader(csv_text.strip().splitlines()))
    if not reader: raise HTTPException(400, "No rows to import")
    imported = []
    skipped = []
    for r in reader:
        try:
            if entity == "items":
                sku = (r.get("sku") or "").strip().upper()
                name = (r.get("name") or "").strip()
                unit = (r.get("unit") or "EA").strip().upper()
                if not sku or not name: skipped.append({"row": r, "reason": "sku and name required"}); continue
                if db.scalar(select(Item).where(Item.company_id == company_id, Item.sku == sku)):
                    skipped.append({"row": r, "reason": "duplicate sku"}); continue
                obj = Item(company_id=company_id, sku=sku, name=name, unit=unit)
                db.add(obj); db.flush()
                imported.append({"id": obj.id, "sku": obj.sku, "name": obj.name})
            elif entity == "parties":
                ptype = (r.get("party_type") or "customer").strip().lower()
                code = (r.get("code") or "").strip().upper()
                name = (r.get("name") or "").strip()
                credit_limit = Decimal((r.get("credit_limit") or "0").strip())
                if not code or not name or ptype not in {"customer","supplier"}: skipped.append({"row": r, "reason": "party_type must be customer|supplier, code and name required"}); continue
                if db.scalar(select(Party).where(Party.company_id == company_id, Party.code == code)):
                    skipped.append({"row": r, "reason": "duplicate code"}); continue
                obj = Party(company_id=company_id, party_type=ptype, code=code, name=name, credit_limit=credit_limit)
                db.add(obj); db.flush()
                imported.append({"id": obj.id, "code": obj.code, "name": obj.name})
            else:
                raise HTTPException(400, "Only items and parties supported")
        except Exception as exc:
            skipped.append({"row": r, "reason": str(exc)})
    db.commit()
    return {"entity": entity, "imported": imported, "skipped": skipped, "total_rows": len(reader)}

@router.get("/admin/smtp-settings")
def get_smtp_settings(db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    obj = db.scalar(select(SmtpSetting))
    if not obj: return {"configured": False}
    return {"configured": True, "host": obj.host, "port": obj.port, "username": obj.username, "from_address": obj.from_address, "use_tls": obj.use_tls, "active": obj.active, "updated_at": obj.updated_at}

@router.put("/admin/smtp-settings")
def update_smtp_settings(data: SmtpSettingCreate, db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    obj = db.scalar(select(SmtpSetting))
    payload = data.model_dump()
    if obj and not payload.get("password"):
        payload.pop("password", None)
    if payload.get("password"):
        payload["password"] = encrypt_secret(payload["password"])
    if not obj:
        obj = SmtpSetting(**payload)
        db.add(obj)
    else:
        for k, v in payload.items():
            setattr(obj, k, v)
    db.commit(); db.refresh(obj)
    return {"configured": True, "host": obj.host, "port": obj.port, "username": obj.username, "from_address": obj.from_address, "use_tls": obj.use_tls, "active": obj.active}

@router.get("/admin/sso-settings")
def get_sso_settings(db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    obj = db.scalar(select(SsoSetting))
    if not obj: return {"configured": False}
    return {"configured": True, "issuer": obj.issuer, "client_id": obj.client_id, "redirect_uri": obj.redirect_uri, "scopes": obj.scopes, "company_id": obj.company_id, "active": obj.active, "updated_at": obj.updated_at}

@router.put("/admin/sso-settings")
def update_sso_settings(data: SsoSettingCreate, db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    obj = db.scalar(select(SsoSetting))
    payload = data.model_dump()
    if obj and not payload.get("client_secret"):
        payload.pop("client_secret", None)
    if payload.get("client_secret"):
        payload["client_secret"] = encrypt_secret(payload["client_secret"])
    if not obj:
        obj = SsoSetting(**payload)
        db.add(obj)
    else:
        for k, v in payload.items():
            setattr(obj, k, v)
    db.commit(); db.refresh(obj)
    return {"configured": True, "issuer": obj.issuer, "client_id": obj.client_id, "redirect_uri": obj.redirect_uri, "scopes": obj.scopes, "company_id": obj.company_id, "active": obj.active}

@router.get("/auth/sso/login")
def sso_login(db: Session = Depends(get_db)):
    obj = db.scalar(select(SsoSetting))
    if not obj or not obj.active or not obj.issuer or not obj.company_id:
        raise HTTPException(404, "SSO not configured")
    from app.services.oidc import auth_url, create_state
    state, _verifier, challenge = create_state(settings.secret_key, obj.issuer, obj.client_id,
                                              obj.redirect_uri, settings.sso_state_seconds)
    return RedirectResponse(url=auth_url(obj.issuer, obj.client_id, obj.redirect_uri, obj.scopes,
                                         state, code_challenge=challenge))


@router.get("/auth/sso/callback")
def sso_callback(code: str, state: str = Query(...), db: Session = Depends(get_db)):
    obj = db.scalar(select(SsoSetting))
    if not obj or not obj.active or not obj.issuer or not obj.company_id:
        raise HTTPException(404, "SSO not configured")
    from app.services.oidc import exchange_code, userinfo, validate_state
    try:
        verifier, nonce = validate_state(state, settings.secret_key, obj.issuer, obj.client_id,
                                         obj.redirect_uri)
        tokens = exchange_code(obj.issuer, obj.client_id, decrypt_secret(obj.client_secret), obj.redirect_uri, code,
                               code_verifier=verifier, nonce=nonce)
        info = userinfo(obj.issuer, tokens["access_token"])
    except (ValueError, KeyError) as exc:
        raise HTTPException(401, str(exc) or "SSO callback validation failed") from exc
    email = (info.get("email") or info.get("preferred_username") or "").strip().lower()
    if not email or info.get("email_verified") is False:
        raise HTTPException(403, "SSO identity must provide a verified email address")
    local_part = email.split("@")[0]
    user = db.scalar(select(User).where(User.company_id == obj.company_id,
                                        User.username == local_part, User.active.is_(True)))
    if not user:
        raise HTTPException(403, "No active local user for this SSO identity in the configured company")
    permissions = permissions_for_user(db, user.id)
    access = create_access_token(str(user.id), user.company_id, permissions, settings.secret_key, settings.access_token_minutes * 60)
    refresh = create_refresh_token()
    payload = decode_access_token(access, settings.secret_key)
    db.add(AuthSession(user_id=user.id, token_id=payload["jti"], refresh_token_hash=hash_refresh_token(refresh), expires_at=utcnow() + timedelta(days=settings.refresh_token_days)))
    db.commit()
    return {"access_token": access, "refresh_token": refresh, "token_type": "bearer", "expires_in": settings.access_token_minutes * 60, "permissions": permissions, "must_change_password": user.must_change_password}

@router.post("/auth/change-password")
def change_password(data:ChangePasswordRequest,db:Session=Depends(get_db), principal=Depends(require_permission("data:write"))):
    try:
        user_id=int(principal["sub"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(401, "Authentication required") from exc
    user=db.get(User,user_id)
    if not user or not user.active:
        raise HTTPException(401,"Current credentials invalid")
    if user.company_id != data.company_id or user.username != data.username.strip().lower():
        raise HTTPException(403, "Password change is only allowed for the authenticated user")
    if not verify_password(data.current_password,user.password_hash):
        raise HTTPException(401,"Current credentials invalid")
    try:
        validate_password(data.new_password)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc
    user.password_hash=hash_password(data.new_password);user.must_change_password=False;user.failed_login_count=0;user.locked_until=None
    # Revoke every other session for this account; the session that just proved
    # knowledge of the old password stays signed in.
    for other_session in db.scalars(select(AuthSession).where(AuthSession.user_id==user.id, AuthSession.revoked_at.is_(None))).all():
        if other_session.token_id != principal.get("jti"):
            other_session.revoked_at=utcnow()
    db.commit();db.refresh(user)
    db.add(SecurityEvent(company_id=user.company_id,event_type="password_change",username=user.username,outcome="success"));db.commit()
    return {"changed":True,"must_change_password":False}

@router.get("/search")
def search_endpoint(company_id: int, q: str = "", limit: int = 20, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    from app.services.search import global_search
    return global_search(db, company_id, q, limit)


@router.get("/approvals")
def list_approvals(company_id: int, status: str | None = None, db: Session = Depends(get_db),
                   principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(ApprovalRecord).where(ApprovalRecord.company_id == company_id)
    if status: q = q.where(ApprovalRecord.status == status)
    return [{"id": x.id, "entity_type": x.entity_type, "entity_id": x.entity_id, "action": x.action,
             "status": x.status, "requested_by": x.requested_by, "approved_by": x.approved_by,
             "reason": x.reason, "version": x.version, "decided_at": x.decided_at}
            for x in db.scalars(q.order_by(ApprovalRecord.id.desc())).all()]


@router.post("/approvals")
def request_approval(data:ApprovalCreate,db:Session=Depends(get_db),principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    obj=ApprovalRecord(company_id=data.company_id,entity_type=data.entity_type,entity_id=data.entity_id,action=data.action,requested_by=str(principal['sub']),reason=data.reason)
    db.add(obj);db.commit();db.refresh(obj);return {"id":obj.id,"status":obj.status,"version":obj.version}


@router.post("/approvals/{approval_id}/approve")
def approve_action(approval_id:int,data:ApprovalDecision,db:Session=Depends(get_db),principal=Depends(require_permission("data:approve"))):
    obj=db.get(ApprovalRecord,approval_id)
    if not obj:raise HTTPException(404,"Approval not found")
    require_company_access(principal, obj.company_id)
    if obj.status!="pending":raise HTTPException(409,"Approval is no longer pending")
    try:
        require_distinct_actor(obj.requested_by,str(principal['sub']),obj.action);obj.version=require_version(data.expected_version,obj.version)
    except (PermissionError,ValueError) as exc:raise HTTPException(409,str(exc)) from exc
    obj.status="approved";obj.approved_by=str(principal['sub']);obj.reason=data.reason;obj.decided_at=utcnow();db.commit()
    return {"id":obj.id,"status":obj.status,"version":obj.version,"approved_by":obj.approved_by}


# --- Manufacturing / MRP ---
@router.get("/bill-of-materials")
def list_boms(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(BillOfMaterial).where(BillOfMaterial.company_id == company_id).order_by(BillOfMaterial.created_at.desc())).all()

@router.post("/bill-of-materials")
def create_bom(data: BillOfMaterialCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    item = db.get(Item, data.item_id)
    if not item or item.company_id != data.company_id: raise HTTPException(404, "Item not found for company")
    bom = BillOfMaterial(company_id=data.company_id, item_id=data.item_id, revision=data.revision, description=data.description)
    db.add(bom); db.commit(); db.refresh(bom)
    return bom

@router.post("/bill-of-materials/{bom_id}/lines")
def add_bom_line(bom_id: int, data: BillOfMaterialLineCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    bom = db.get(BillOfMaterial, bom_id)
    if not bom: raise HTTPException(404, "BOM not found")
    require_company_access(principal, bom.company_id)
    component = db.get(Item, data.component_id)
    if not component or component.company_id != bom.company_id: raise HTTPException(404, "Component item not found for company")
    line = BillOfMaterialLine(bom_id=bom_id, component_id=data.component_id, quantity=data.quantity)
    db.add(line); db.commit(); db.refresh(line)
    return line

@router.get("/work-orders")
def list_work_orders(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(WorkOrder).where(WorkOrder.company_id == company_id).order_by(WorkOrder.created_at.desc())).all()

@router.post("/work-orders")
def create_work_order(data: WorkOrderCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    if data.bom_id is None: raise HTTPException(400, "bom_id is required")
    bom = db.get(BillOfMaterial, data.bom_id)
    if not bom or bom.company_id != data.company_id: raise HTTPException(404, "BOM not found for company")
    wo = WorkOrder(company_id=data.company_id, number=data.number, bom_id=bom.id, status=data.status,
                   planned_date=data.planned_date, scheduled_date=data.scheduled_date, quantity=data.quantity)
    db.add(wo); db.commit(); db.refresh(wo)
    return wo

@router.post("/work-orders/{work_order_id}/cancel")
def cancel_work_order(work_order_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    obj = entity_for_company(db, WorkOrder, work_order_id, principal, "Work order")
    _cancel_document(db, obj, {"draft", "planned", "released"}, "work_order", principal)
    return obj


@router.post("/goods-receipts/{receipt_id}/void")
def void_goods_receipt(receipt_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    """Void a posted goods receipt: restore PO received quantities and pull the stock back out.

    Blocked (409) when the received stock has already been consumed or the
    receipt has a posted GL journal (reverse the journal first).
    """
    from app.domain.inventory_rules import apply_movement
    receipt = db.scalar(select(GoodsReceipt).options(selectinload(GoodsReceipt.lines)).where(GoodsReceipt.id == receipt_id))
    if not receipt: raise HTTPException(404, "Goods receipt not found")
    require_company_access(principal, receipt.company_id)
    if receipt.status != "posted": raise HTTPException(409, "Only a posted goods receipt can be voided")
    journal = db.scalar(select(JournalEntry).where(JournalEntry.company_id == receipt.company_id,
                                                  JournalEntry.source_type == "goods_receipt",
                                                  JournalEntry.source_id == str(receipt.id),
                                                  JournalEntry.status == "posted"))
    if journal: raise HTTPException(409, f"Goods receipt has a posted GL journal ({journal.id}); reverse it first")
    order = db.scalar(select(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).where(PurchaseOrder.id == receipt.purchase_order_id))
    movements = db.scalars(select(InventoryMovement).where(
        InventoryMovement.company_id == receipt.company_id,
        InventoryMovement.reference_type == "goods_receipt",
        InventoryMovement.reference_id == str(receipt.id))).all()
    totals: dict[tuple[int, int], list[Decimal]] = {}
    for movement in movements:
        key = (movement.item_id, movement.warehouse_id)
        qty, val = totals.get(key, [Decimal("0"), Decimal("0")])
        totals[key] = [qty + Decimal(movement.quantity), val + Decimal(movement.movement_value)]
    prepared = []
    try:
        for (item_id, warehouse_id), (qty, val) in totals.items():
            balance = get_inventory_balance(db, receipt.company_id, item_id, warehouse_id)
            policy = get_inventory_policy(db, receipt.company_id, item_id, warehouse_id)
            new_on_hand = apply_movement(balance.on_hand_quantity, "issue", qty, policy.allow_negative if policy else False)
            prepared.append((item_id, warehouse_id, balance, new_on_hand, qty, val))
    except ValueError as exc: raise HTTPException(409, f"Received stock was already consumed: {exc}") from exc
    for item_id, warehouse_id, balance, new_on_hand, qty, val in prepared:
        unit_cost = balance.average_cost
        balance.on_hand_quantity = new_on_hand
        balance.inventory_value = max(Decimal(balance.inventory_value) - val, Decimal("0"))
        balance.average_cost = ((Decimal(balance.inventory_value) / Decimal(balance.on_hand_quantity)).quantize(Decimal("0.01"))
                                if balance.on_hand_quantity else Decimal("0"))
        db.add(InventoryMovement(company_id=receipt.company_id, item_id=item_id, warehouse_id=warehouse_id,
                                 movement_type="receipt_void", movement_date=business_date(), quantity=qty,
                                 signed_quantity=-qty, unit_cost=unit_cost, movement_value=val,
                                 reference_type="goods_receipt_void", reference_id=str(receipt.id),
                                 notes=f"Void goods receipt {receipt.number}"))
    received_by_line = {line.purchase_order_line_id: Decimal(line.quantity) for line in receipt.lines}
    for line in order.lines:
        if line.id in received_by_line:
            line.received_quantity = max(Decimal(line.received_quantity) - received_by_line[line.id], Decimal("0"))
    if all(Decimal(x.received_quantity) == Decimal(x.quantity) for x in order.lines):
        order.status = "received"
    elif any(Decimal(x.received_quantity) > 0 for x in order.lines):
        order.status = "partially_received"
    else:
        order.status = "confirmed"
    receipt.status = "voided"
    audit(db, "void", "goods_receipt", receipt.id, receipt.number, actor=str(principal["sub"]), company_id=receipt.company_id)
    db.commit(); db.refresh(receipt)
    return {"id": receipt.id, "number": receipt.number, "status": receipt.status, "order_status": order.status}


@router.post("/sales-deliveries/{delivery_id}/void")
def void_sales_delivery(delivery_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    """Void a posted sales delivery: return the issued stock and reopen the order.

    Blocked (409) when the order has already been invoiced.
    """
    delivery = db.scalar(select(SalesDelivery).options(selectinload(SalesDelivery.lines)).where(SalesDelivery.id == delivery_id))
    if not delivery: raise HTTPException(404, "Sales delivery not found")
    require_company_access(principal, delivery.company_id)
    if delivery.status != "posted": raise HTTPException(409, "Only a posted sales delivery can be voided")
    order = db.scalar(select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.id == delivery.sales_order_id))
    if order and order.status == "invoiced":
        raise HTTPException(409, "Sales order is invoiced; void or reverse the invoice before voiding its delivery")
    movements = db.scalars(select(InventoryMovement).where(
        InventoryMovement.company_id == delivery.company_id,
        InventoryMovement.reference_type == "sales_delivery",
        InventoryMovement.reference_id == str(delivery.id))).all()
    for movement in movements:
        balance = get_inventory_balance(db, delivery.company_id, movement.item_id, movement.warehouse_id)
        qty = Decimal(movement.quantity); val = Decimal(movement.movement_value)
        balance.on_hand_quantity = Decimal(balance.on_hand_quantity) + qty
        balance.inventory_value = Decimal(balance.inventory_value) + val
        balance.average_cost = ((Decimal(balance.inventory_value) / Decimal(balance.on_hand_quantity)).quantize(Decimal("0.01"))
                                if balance.on_hand_quantity else Decimal("0"))
        db.add(InventoryMovement(company_id=delivery.company_id, item_id=movement.item_id,
                                 warehouse_id=movement.warehouse_id, movement_type="receipt",
                                 movement_date=business_date(), quantity=qty, signed_quantity=qty,
                                 unit_cost=movement.unit_cost, movement_value=val,
                                 reference_type="sales_delivery_void", reference_id=str(delivery.id),
                                 notes=f"Void sales delivery {delivery.number}"))
    delivery.status = "voided"
    db.flush()
    if order:
        any_delivered = False
        all_delivered = True
        for line in order.lines:
            total = db.scalar(select(func.coalesce(func.sum(SalesDeliveryLine.quantity), 0))
                              .join(SalesDelivery, SalesDelivery.id == SalesDeliveryLine.delivery_id)
                              .where(SalesDelivery.sales_order_id == order.id, SalesDelivery.status == "posted",
                                     SalesDeliveryLine.sales_order_line_id == line.id)) or Decimal("0")
            if Decimal(total) > 0: any_delivered = True
            if Decimal(total) < Decimal(line.quantity): all_delivered = False
        order.status = "delivered" if all_delivered else ("partially_delivered" if any_delivered else "confirmed")
    audit(db, "void", "sales_delivery", delivery.id, delivery.number, actor=str(principal["sub"]), company_id=delivery.company_id)
    db.commit(); db.refresh(delivery)
    return {"id": delivery.id, "number": delivery.number, "status": delivery.status,
            "order_status": order.status if order else None}


@router.post("/work-orders/{work_order_id}/issue")
def issue_work_order_components(work_order_id: int, data: WorkOrderIssue, db: Session = Depends(get_db),
                                principal=Depends(require_permission("data:write"))):
    """Consume BOM components from stock into WIP, accumulating ``wip_cost``."""
    from app.domain.inventory_rules import apply_movement, issue_value
    wo = entity_for_company(db, WorkOrder, work_order_id, principal, "Work order")
    if wo.status in {"completed", "cancelled"}: raise HTTPException(409, "Work order is closed")
    bom = db.scalar(select(BillOfMaterial).options(selectinload(BillOfMaterial.lines)).where(BillOfMaterial.id == wo.bom_id))
    if not bom: raise HTTPException(404, "BOM not found")
    components = {line.component_id for line in bom.lines}
    for line in data.lines:
        if line.item_id not in components:
            raise HTTPException(404, "Item is not a component of this work order's BOM")
    requested: dict[int, Decimal] = {}
    for line in data.lines:
        requested[line.item_id] = requested.get(line.item_id, Decimal("0")) + Decimal(line.quantity)
    prepared = []
    try:
        for item_id, quantity in requested.items():
            ensure_inventory_entities(db, wo.company_id, item_id, data.warehouse_id)
            balance = get_inventory_balance(db, wo.company_id, item_id, data.warehouse_id)
            policy = get_inventory_policy(db, wo.company_id, item_id, data.warehouse_id)
            new_on_hand = apply_movement(balance.on_hand_quantity, "issue", quantity, policy.allow_negative if policy else False)
            value = issue_value(quantity, balance.average_cost)
            prepared.append((item_id, quantity, balance, new_on_hand, value))
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    total = Decimal("0")
    issued = []
    for item_id, quantity, balance, new_on_hand, value in prepared:
        balance.on_hand_quantity = new_on_hand
        balance.inventory_value = max(Decimal(balance.inventory_value) - value, Decimal("0"))
        total += value
        issued.append({"item_id": item_id, "quantity": str(quantity), "value": str(value)})
        db.add(InventoryMovement(company_id=wo.company_id, item_id=item_id, warehouse_id=data.warehouse_id,
                                 movement_type="issue", movement_date=business_date(), quantity=quantity,
                                 signed_quantity=-quantity, unit_cost=balance.average_cost, movement_value=value,
                                 reference_type="work_order", reference_id=str(wo.id),
                                 notes=data.notes or f"Components for work order {wo.number}"))
    wo.wip_cost = Decimal(wo.wip_cost or 0) + total
    if wo.status == "draft": wo.status = "released"
    if total > 0:
        profile = db.scalar(select(PostingProfile).where(PostingProfile.company_id == wo.company_id, PostingProfile.profile_type == "procurement"))
        if not profile or not profile.inventory_account_id or not profile.clearing_account_id:
            raise HTTPException(409, "Procurement posting profile incomplete; configure inventory and clearing accounts")
        first_movement_id = db.scalars(select(InventoryMovement.id).where(
            InventoryMovement.company_id == wo.company_id, InventoryMovement.reference_type == "work_order",
            InventoryMovement.reference_id == str(wo.id)).order_by(InventoryMovement.id)).first()
        entry = _post_source_journal(db, wo.company_id, business_date(), f"WIP-{wo.number[:48]}",
                                     f"Components issued to work order {wo.number}",
                                     [(profile.clearing_account_id, total, wo.number)],
                                     [(profile.inventory_account_id, total, wo.number)],
                                     source_type="work_order_issue", source_id=f"{wo.id}:{first_movement_id}",
                                     actor=str(principal["sub"]))
        if entry is None: raise HTTPException(409, "Work order issue was already posted")
    audit(db, "issue", "work_order", wo.id, f"cost={total}", actor=str(principal["sub"]), company_id=wo.company_id)
    db.commit(); db.refresh(wo)
    return {"work_order_id": wo.id, "status": wo.status, "wip_cost": str(wo.wip_cost), "issued": issued}


@router.post("/work-orders/{work_order_id}/receipt")
def receive_work_order(work_order_id: int, data: WorkOrderReceipt, db: Session = Depends(get_db),
                       principal=Depends(require_permission("data:write"))):
    """Produce the finished good from WIP at average WIP cost, completing the order."""
    wo = entity_for_company(db, WorkOrder, work_order_id, principal, "Work order")
    if wo.status in {"completed", "cancelled"}: raise HTTPException(409, "Work order is closed")
    bom = db.get(BillOfMaterial, wo.bom_id)
    if not bom: raise HTTPException(404, "BOM not found")
    wip = Decimal(wo.wip_cost or 0)
    if wip <= 0: raise HTTPException(409, "Issue components before receiving finished goods")
    ensure_inventory_entities(db, wo.company_id, bom.item_id, data.warehouse_id)
    quantity = Decimal(wo.quantity)
    if quantity <= 0: raise HTTPException(409, "Work order quantity must be greater than zero")
    unit_cost = (wip / quantity).quantize(Decimal("0.01"))
    record_inventory_movement(db, company_id=wo.company_id, item_id=bom.item_id, warehouse_id=data.warehouse_id,
                              movement_type="receipt", movement_date=business_date(), quantity=quantity,
                              unit_cost=unit_cost, reference_type="work_order", reference_id=str(wo.id),
                              notes=data.notes or f"Finished goods for work order {wo.number}",
                              actor=str(principal["sub"]))
    produced_value = (unit_cost * quantity).quantize(Decimal("0.01"))
    cost_variance = (wip - produced_value).quantize(Decimal("0.01"))
    profile = db.scalar(select(PostingProfile).where(PostingProfile.company_id == wo.company_id, PostingProfile.profile_type == "procurement"))
    if not profile or not profile.inventory_account_id or not profile.clearing_account_id:
        raise HTTPException(409, "Procurement posting profile incomplete; configure inventory and clearing accounts")
    if cost_variance != 0 and not profile.expense_account_id:
        raise HTTPException(409, "Procurement posting profile incomplete; configure an expense account for manufacturing variances")
    debits, credit_lines = [], []
    if produced_value > 0:
        debits.append((profile.inventory_account_id, produced_value, wo.number))
        credit_lines.append((profile.clearing_account_id, produced_value, wo.number))
    if cost_variance > 0:
        debits.append((profile.expense_account_id, cost_variance, wo.number))
        credit_lines.append((profile.clearing_account_id, cost_variance, wo.number))
    elif cost_variance < 0:
        debits.append((profile.clearing_account_id, -cost_variance, wo.number))
        credit_lines.append((profile.expense_account_id, -cost_variance, wo.number))
    entry = _post_source_journal(db, wo.company_id, business_date(), f"WOP-{wo.number[:48]}",
                                 f"Finished goods receipt {wo.number}", debits, credit_lines,
                                 source_type="work_order_receipt", source_id=str(wo.id),
                                 actor=str(principal["sub"]))
    if entry is None: raise HTTPException(409, "Work order receipt was already posted")
    wo.wip_cost = Decimal("0")
    wo.status = "completed"
    wo.completed_date = business_date()
    audit(db, "receipt", "work_order", wo.id, f"unit_cost={unit_cost}; variance={cost_variance}",
          actor=str(principal["sub"]), company_id=wo.company_id)
    db.commit(); db.refresh(wo)
    return {"work_order_id": wo.id, "status": wo.status, "finished_item_id": bom.item_id,
            "quantity": str(quantity), "unit_cost": str(unit_cost), "cost_variance": str(cost_variance),
            "wip_cost": str(wo.wip_cost)}


# --- Projects ---
@router.get("/projects")
def list_projects(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(Project).where(Project.company_id == company_id).order_by(Project.created_at.desc())).all()

@router.post("/projects")
def create_project(data: ProjectCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    p = Project(company_id=data.company_id, code=data.code, name=data.name, description=data.description,
                start_date=data.start_date, end_date=data.end_date, status=data.status, budget=data.budget)
    db.add(p); db.commit(); db.refresh(p)
    return p

@router.get("/projects/{project_id}/tasks")
def list_project_tasks(project_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    entity_for_company(db, Project, project_id, principal, "Project")
    return db.scalars(select(ProjectTask).where(ProjectTask.project_id == project_id).order_by(ProjectTask.order)).all()

@router.post("/projects/{project_id}/tasks")
def create_project_task(project_id: int, data: ProjectTaskCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    project = db.get(Project, project_id)
    if not project: raise HTTPException(404, "Project not found")
    require_company_access(principal, project.company_id)
    task = ProjectTask(project_id=project_id, name=data.name, description=data.description, order=data.order,
                       status=data.status, assigned_to=data.assigned_to, due_date=data.due_date,
                       estimated_hours=data.estimated_hours, actual_hours=data.actual_hours)
    db.add(task); db.commit(); db.refresh(task)
    return task


@router.get("/projects/{project_id}/milestones")
def list_project_milestones(project_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    return db.scalars(select(ProjectMilestone).where(
        ProjectMilestone.project_id == project.id).order_by(ProjectMilestone.due_date, ProjectMilestone.id)).all()


@router.post("/projects/{project_id}/milestones")
def create_project_milestone(project_id: int, data: ProjectMilestoneCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    obj = ProjectMilestone(company_id=project.company_id, project_id=project.id, name=data.name,
                           due_date=data.due_date, amount=data.amount)
    db.add(obj); db.flush()
    audit(db, "create", "project_milestone", obj.id, obj.name, actor=str(principal["sub"]), company_id=project.company_id)
    db.commit(); db.refresh(obj)
    return obj


@router.patch("/projects/{project_id}/milestones/{milestone_id}")
def update_project_milestone(project_id: int, milestone_id: int, name: str | None = None,
                             due_date: date | None = None, amount: Decimal | None = None,
                             status: str | None = None,
                             db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    obj = db.get(ProjectMilestone, milestone_id)
    if not obj or obj.project_id != project.id or obj.company_id != project.company_id:
        raise HTTPException(404, "Milestone not found for project")
    if name is not None: obj.name = name
    if due_date is not None: obj.due_date = due_date
    if amount is not None: obj.amount = amount
    if status is not None:
        if status not in {"open", "achieved", "cancelled"}:
            raise HTTPException(400, "Invalid milestone status")
        obj.status = status
        obj.achieved_at = utcnow() if status == "achieved" else None
    audit(db, "update", "project_milestone", obj.id, obj.name, actor=str(principal["sub"]), company_id=obj.company_id)
    db.commit(); db.refresh(obj)
    return obj


@router.delete("/projects/{project_id}/milestones/{milestone_id}")
def delete_project_milestone(project_id: int, milestone_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    obj = db.get(ProjectMilestone, milestone_id)
    if not obj or obj.project_id != project.id or obj.company_id != project.company_id:
        raise HTTPException(404, "Milestone not found for project")
    db.delete(obj)
    audit(db, "delete", "project_milestone", milestone_id, obj.name, actor=str(principal["sub"]), company_id=obj.company_id)
    db.commit()
    return {"deleted": True, "id": milestone_id}


@router.post("/projects/{project_id}/billable-invoice")
def bill_project_time(project_id: int, customer_id: int, invoice_date: date, due_date: date,
                      db: Session = Depends(get_db), principal=Depends(require_permission("finance:invoice"))):
    """Draft an AR invoice from recorded billable time entries.

    Entries move recorded -> invoiced and link to the new invoice; a later
    POST /invoices/{id}/post posts the GL journal atomically (Phase 2B).
    """
    project = entity_for_company(db, Project, project_id, principal, "Project")
    if due_date < invoice_date:
        raise HTTPException(400, "due_date cannot precede invoice_date")
    customer = db.get(Party, customer_id)
    if not customer or customer.company_id != project.company_id or customer.party_type != "customer":
        raise HTTPException(404, "Customer not found for company")
    entries = db.scalars(select(ProjectTimeEntry).where(
        ProjectTimeEntry.company_id == project.company_id,
        ProjectTimeEntry.project_id == project.id,
        ProjectTimeEntry.billable.is_(True),
        ProjectTimeEntry.status == "recorded").order_by(ProjectTimeEntry.work_date, ProjectTimeEntry.id)).all()
    if not entries:
        raise HTTPException(409, "No recorded billable time entries to invoice")
    total = sum((Decimal(e.amount) for e in entries), Decimal("0"))
    if total <= 0:
        raise HTTPException(409, "Billable time total must be greater than zero")
    company = db.get(Company, project.company_id)
    number = next_number(db, project.company_id, "ar_invoice")
    invoice = Invoice(company_id=project.company_id, party_id=customer.id, invoice_type="ar",
                      number=number, invoice_date=invoice_date, due_date=due_date,
                      currency=company.base_currency if company else "INR",
                      description=f"Billable time for project {project.code}")
    invoice.lines = [InvoiceLine(
        description=f"{e.work_date} — {e.hours}h" + (f" ({e.description})" if e.description else ""),
        quantity=e.hours, unit_price=e.hourly_rate, tax_rate=Decimal("0")) for e in entries]
    invoice.recalculate()
    db.add(invoice); db.flush()
    for entry in entries:
        entry.status = "invoiced"; entry.invoice_id = invoice.id
    audit(db, "create", "ar_invoice", invoice.id, invoice.number, actor=str(principal["sub"]), company_id=project.company_id)
    db.commit(); db.refresh(invoice)
    return invoice_view(invoice) | {"journal_entry_id": None, "entries_count": len(entries), "project_id": project.id}

# --- Maintenance / Assets ---
@router.get("/maintenance-assets")
def list_maintenance_assets(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(MaintenanceAsset).where(MaintenanceAsset.company_id == company_id).order_by(MaintenanceAsset.created_at.desc())).all()

@router.post("/maintenance-assets")
def create_maintenance_asset(data: MaintenanceAssetCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    a = MaintenanceAsset(company_id=data.company_id, code=data.code, name=data.name, category=data.category,
                         purchase_date=data.purchase_date, warranty_expiry=data.warranty_expiry,
                         location=data.location, status=data.status)
    db.add(a); db.commit(); db.refresh(a)
    return a

@router.get("/maintenance-work-orders")
def list_maintenance_work_orders(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(MaintenanceWorkOrder).where(MaintenanceWorkOrder.company_id == company_id).order_by(MaintenanceWorkOrder.created_at.desc())).all()

@router.post("/maintenance-work-orders")
def create_maintenance_work_order(data: MaintenanceWorkOrderCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    asset = db.get(MaintenanceAsset, data.asset_id)
    if not asset or asset.company_id != data.company_id: raise HTTPException(404, "Asset not found for company")
    wo = MaintenanceWorkOrder(company_id=data.company_id, number=data.number, asset_id=data.asset_id,
                              requested_by=data.requested_by, work_description=data.work_description,
                              status=data.status, priority=data.priority, requested_date=data.requested_date)
    db.add(wo); db.commit(); db.refresh(wo)
    return wo

# --- Finance / Consolidation & Treasury ---
@router.get("/ledger-consolidations")
def list_ledger_consolidations(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(LedgerConsolidation).where(LedgerConsolidation.company_id == company_id).order_by(LedgerConsolidation.created_at.desc())).all()

@router.post("/ledger-consolidations")
def create_ledger_consolidation(data: LedgerConsolidationCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    c = LedgerConsolidation(company_id=data.company_id, period_start=data.period_start, period_end=data.period_end,
                            status=data.status, notes=data.notes)
    db.add(c); db.commit(); db.refresh(c)
    return c

@router.get("/treasury-accounts")
def list_treasury_accounts(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(TreasuryAccount).where(TreasuryAccount.company_id == company_id).order_by(TreasuryAccount.created_at.desc())).all()

@router.post("/treasury-accounts")
def create_treasury_account(data: TreasuryAccountCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    if data.bank_account_id is not None:
        bank = db.get(BankAccount, data.bank_account_id)
        if not bank or bank.company_id != data.company_id: raise HTTPException(404, "Bank account not found for company")
    t = TreasuryAccount(company_id=data.company_id, code=data.code, name=data.name, currency=data.currency,
                        balance=data.balance, account_type=data.account_type, bank_account_id=data.bank_account_id,
                        active=data.active)
    db.add(t); db.commit(); db.refresh(t)
    return t

# --- Phase 4: exports, landed cost, report scheduling ---
@router.get("/invoices/export.xlsx")
def export_invoices_xlsx(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    from io import BytesIO

    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = "Invoices"
    ws.append(["id", "number", "invoice_type", "party_id", "invoice_date", "due_date", "total_amount", "paid_amount", "status"])
    for inv in db.scalars(select(Invoice).where(Invoice.company_id == company_id)).all():
        ws.append([inv.id, inv.number, inv.invoice_type, inv.party_id,
                   inv.invoice_date.isoformat(), inv.due_date.isoformat(),
                   float(inv.total_amount or 0), float(inv.paid_amount or 0), inv.status])
    buf = BytesIO(); wb.save(buf); buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": "attachment; filename=invoices.xlsx"})

@router.get("/invoices/{invoice_id}/pdf")
def export_invoice_pdf(invoice_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    inv = db.scalar(select(Invoice).options(selectinload(Invoice.lines)).where(Invoice.id == invoice_id))
    if not inv: raise HTTPException(404, "Invoice not found")
    require_company_access(principal, inv.company_id)
    party = db.get(Party, inv.party_id)
    company = db.get(Company, inv.company_id)
    from io import BytesIO

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=18*mm, leftMargin=18*mm, topMargin=18*mm, bottomMargin=18*mm)
    styles = getSampleStyleSheet()
    title_style = styles['Title']
    normal = styles['Normal']
    body = []

    # header
    header = Table([
        [Paragraph(f"<b>{pdf_text(company.name) if company else 'PeaOps ERP'}</b>", title_style),
         Paragraph(f"<b>INVOICE</b><br/><b>{pdf_text(inv.number)}</b>", styles['Heading2'])],
        [Paragraph(f"{pdf_text(company.code) if company else ''} &nbsp;•&nbsp; {company.base_currency if company else 'INR'}", normal),
         Paragraph(f"{inv.invoice_date} &nbsp;•&nbsp; Due: {inv.due_date}", normal)],
    ], colWidths=[90*mm, 90*mm])
    header.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('BOTTOMPADDING',(0,0),(-1,-1),6)]))
    body.append(header)
    body.append(Spacer(1, 6))

    # party
    party_tbl = Table([
        [Paragraph('<b>Bill To</b>', styles['Heading3'])],
        [Paragraph(f"{pdf_text(party.name)} ({pdf_text(party.code)})" if party else 'Unknown Party', normal)],
        [Paragraph(f"GSTIN: {pdf_text(party.gstin) if party and party.gstin else '—'}", normal)],
    ], colWidths=[180*mm])
    party_tbl.setStyle(TableStyle([('BOTTOMPADDING',(0,0),(-1,-1),2)]))
    body.append(party_tbl)
    body.append(Spacer(1, 6))

    # lines table
    headers = ['#', 'Description', 'Qty', 'Unit Price', 'Tax %', 'Net']
    rows = [headers]
    for idx, line in enumerate(inv.lines or []):
        rows.append([str(idx + 1), line.description, str(line.quantity), f"{line.unit_price:.2f}", f"{line.tax_rate:.2f}", f"{line.net_amount:.2f}"])
    rows.append(['', Paragraph('<b>Totals</b>', normal), '', '', '', ''])
    rows.append(['', '', '', 'Subtotal', '', f"{inv.subtotal:.2f}"])
    rows.append(['', '', '', 'Tax', '', f"{inv.tax_amount:.2f}"])
    rows.append(['', '', '', Paragraph('<b>Total</b>', normal), '', Paragraph(f"<b>{inv.total_amount:.2f}</b>", normal)])
    tbl = Table(rows, colWidths=[10*mm, 70*mm, 20*mm, 25*mm, 20*mm, 35*mm])
    tbl.setStyle(TableStyle([
        ('BACKGROUND',(0,0),(-1,0),colors.HexColor('#f0f4f8')),
        ('GRID',(0,0),(-1,0),0.5,colors.HexColor('#dde3ea')),
        ('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),
        ('FONTNAME',(0,-3),(-1,-1),'Helvetica-Bold'),
        ('LINEABOVE',(0,-3),(-1,-3),0.5,colors.HexColor('#a0aec0')),
        ('LINEBELOW',(0,-1),(-1,-1),1,colors.HexColor('#4a5568')),
        ('VALIGN',(0,0),(-1,-1),'MIDDLE'),
        ('PADDING',(0,0),(-1,-1),4),
    ]))
    body.append(tbl)
    body.append(Spacer(1, 12))
    body.append(Paragraph(f"Status: {pdf_text(inv.status)}   •   Outstanding: {inv.outstanding}", normal))
    body.append(Paragraph("Generated by PeaOps ERP", styles['Italic']))

    doc.build(body)
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="application/pdf",
                             headers={"Content-Disposition": f"attachment; filename=invoice-{inv.number}.pdf"})

@router.post("/invoices/{invoice_id}/send-email")
def send_invoice_email(invoice_id: int, data: SendInvoiceEmailRequest, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    inv = db.scalar(select(Invoice).options(selectinload(Invoice.lines)).where(Invoice.id == invoice_id))
    if not inv: raise HTTPException(404, "Invoice not found")
    require_company_access(principal, inv.company_id)
    import smtplib
    import ssl
    from email.encoders import encode_base64
    from email.mime.base import MIMEBase
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText

    from app.core.config import settings

    to = (data.to_email or "").strip()
    if not to or "@" not in to:
        raise HTTPException(400, "A valid to_email is required")
    subj = data.subject or f"Invoice {inv.number} from PeaOps ERP"
    txt = data.body or f"Please find attached Invoice {inv.number}.\nTotal: {inv.currency} {inv.total_amount}\nDate: {inv.invoice_date}\nDue: {inv.due_date}\n\nRegards"

    env_smtp = settings.smtp_host
    db_smtp = db.scalar(select(SmtpSetting)) if not env_smtp else None
    use_db = not env_smtp and bool(db_smtp and db_smtp.host and db_smtp.active)
    if not env_smtp and not use_db:
        import urllib.parse
        link = f"mailto:{to}?subject={urllib.parse.quote(subj)}&body={urllib.parse.quote(txt)}"
        return {"sent": False, "reason": "smtp_not_configured", "mailto": link, "to": to, "subject": subj}

    smtp_host = env_smtp or db_smtp.host
    smtp_port = settings.smtp_port if env_smtp else db_smtp.port
    smtp_user = settings.smtp_username if env_smtp else db_smtp.username
    smtp_pass = settings.smtp_password if env_smtp else decrypt_secret(db_smtp.password)
    smtp_from = (settings.smtp_from or settings.smtp_username) if env_smtp else (db_smtp.from_address or db_smtp.username)
    smtp_tls = settings.smtp_tls if env_smtp else db_smtp.use_tls

    msg = MIMEMultipart()
    msg['From'] = smtp_from or smtp_user or "peaops@localhost"
    msg['To'] = to
    msg['Subject'] = subj
    msg.attach(MIMEText(txt, 'plain'))

    from io import BytesIO

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    party = db.get(Party, inv.party_id)
    company = db.get(Company, inv.company_id)
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=18*mm, leftMargin=18*mm, topMargin=18*mm, bottomMargin=18*mm)
    styles = getSampleStyleSheet()
    normal = styles['Normal']
    body_items = []
    header = Table([[Paragraph(f"<b>{pdf_text(company.name) if company else 'PeaOps ERP'}</b>", styles['Title']), Paragraph(f"<b>INVOICE</b><br/><b>{pdf_text(inv.number)}</b>", styles['Heading2'])]], colWidths=[90*mm, 90*mm])
    header.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE')]))
    body_items.append(header); body_items.append(Spacer(1, 6))
    body_items.append(Paragraph(f"Bill To: {pdf_text(party.name) if party else 'Unknown'} ({pdf_text(party.code) if party else ''})", normal)); body_items.append(Spacer(1, 6))
    rows = [['#', 'Description', 'Qty', 'Unit Price', 'Tax %', 'Net']]
    for idx, line in enumerate(inv.lines or []):
        rows.append([str(idx + 1), line.description, str(line.quantity), f"{line.unit_price:.2f}", f"{line.tax_rate:.2f}", f"{line.net_amount:.2f}"])
    rows.append(['', '', '', '', '', f"Subtotal: {inv.subtotal}"])
    rows.append(['', '', '', '', '', f"Tax: {inv.tax_amount}"])
    rows.append(['', '', '', '', '', f"Total: {inv.total_amount}"])
    tbl = Table(rows, colWidths=[10*mm, 70*mm, 20*mm, 25*mm, 20*mm, 35*mm])
    tbl.setStyle(TableStyle([('GRID',(0,0),(-1,0),0.5,colors.HexColor('#dde3ea')),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#f0f4f8')),('FONTNAME',(0,0),(-1,0),'Helvetica-Bold'),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('PADDING',(0,0),(-1,-1),4)]))
    body_items.append(tbl)
    doc.build(body_items)
    buf.seek(0)
    part = MIMEBase('application', 'octet-stream')
    part.set_payload(buf.read())
    encode_base64(part)
    part.add_header('Content-Disposition', f'attachment; filename="invoice-{inv.number}.pdf"')
    msg.attach(part)

    try:
        context = ssl.create_default_context() if smtp_tls else None
        with smtplib.SMTP(smtp_host, smtp_port, context=context) as server:
            if smtp_user:
                server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_from or smtp_user or "peaops@localhost", [to], msg.as_string())

    except Exception as exc:
        raise HTTPException(502, f"SMTP send failed: {exc}") from exc

    db.add(AuditEvent(action="email_invoice", entity_type="invoice", entity_id=str(inv.id), details=f"to={to}")); db.commit()
    return {"sent": True, "to": to, "subject": subj}
def _state_code(value) -> str:
    text = (value or "").strip().upper()
    return text[:2] if len(text) >= 2 and text[:2].isdigit() else ""


def _hsn_for_line(db: Session, company_id: int, line: InvoiceLine) -> str:
    item = db.scalar(select(Item).where(Item.company_id == company_id,
                                        or_(Item.name == line.description, Item.sku == line.description)))
    return (item.hsn_code if item and item.hsn_code else "00000000")


def _build_einvoice_payload(db: Session, inv: Invoice) -> dict:
    buyer = db.get(Party, inv.party_id)
    company = db.get(Company, inv.company_id)
    seller_state = (company.state_code if company else None) or _state_code(company.gstin if company else None)
    buyer_state = _state_code(buyer.gstin if buyer else None)
    intra_state = bool(seller_state and buyer_state and seller_state == buyer_state)
    tax = Decimal(inv.tax_amount or 0)
    half = (tax / 2).quantize(Decimal("0.01"))
    cgst, sgst, igst = (half, half, Decimal("0.00")) if intra_state else (Decimal("0.00"), Decimal("0.00"), tax)
    supply_type = "B2B" if buyer and buyer.gstin else "B2C"
    items = []
    for idx, line in enumerate(inv.lines):
        line_tax = Decimal(line.tax_amount)
        line_half = (line_tax / 2).quantize(Decimal("0.01"))
        line_cgst, line_sgst, line_igst = ((line_half, line_half, Decimal("0.00")) if intra_state
                                          else (Decimal("0.00"), Decimal("0.00"), line_tax))
        net = Decimal(line.net_amount)
        items.append({
            "SlNo": str(idx + 1),
            "HsnCd": _hsn_for_line(db, inv.company_id, line),
            "Dsc": line.description,
            "Qty": float(line.quantity),
            "UnitPrice": float(line.unit_price),
            "AssAmt": float(net),
            "GstRate": float(line.tax_rate),
            "CgstAmt": float(line_cgst),
            "SgstAmt": float(line_sgst),
            "IgstAmt": float(line_igst),
            "TotAmt": float(net + line_tax),
        })
    return {
      "Version": "1.1",
      "TranDtls": {"TaxTyp": "GST", "RegrFlg": supply_type, "SupTyp": supply_type, "RegRev": "N", "RevType": "0"},
      "DocDtls": {"Typ": "INV", "No": inv.number, "Dt": inv.invoice_date.strftime("%d/%m/%Y")},
      "SellerDtls": {"Gstin": (company.gstin if company else None) or "", "LglNm": company.name if company else "Seller",
                     "Addr": {"Addr1": company.address if company else "", "Addr2": "", "Locality": "", "Loc": "",
                              "Pin": "", "Stcd": seller_state}},
      "BuyerDtls": {"Gstin": buyer.gstin if buyer else "", "LglNm": buyer.name if buyer else "Buyer",
                    "Addr": {"Addr1": buyer.address if buyer else "", "Loc": "", "Pin": "", "Stcd": buyer_state},
                    "Pos": buyer_state},
      "ItemList": items,
      "ValDtls": {"AssVal": float(inv.subtotal or 0), "CgstVal": float(cgst), "SgstVal": float(sgst),
                  "IgstVal": float(igst), "CesVal": 0.0, "TotInvVal": float(inv.total_amount or 0), "Discount": 0.0}
    }


@router.post("/invoices/{invoice_id}/gst-einvoice")
def gst_einvoice(invoice_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    inv = db.scalar(select(Invoice).options(selectinload(Invoice.lines)).where(Invoice.id == invoice_id))
    if not inv: raise HTTPException(404, "Invoice not found")
    require_company_access(principal, inv.company_id)
    return _build_einvoice_payload(db, inv)

@router.get("/invoices/{invoice_id}/e-invoice.xml")
def export_invoice_einvoice(invoice_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    inv = db.scalar(select(Invoice).options(selectinload(Invoice.lines)).where(Invoice.id == invoice_id))
    if not inv: raise HTTPException(404, "Invoice not found")
    require_company_access(principal, inv.company_id)
    party = db.get(Party, inv.party_id)
    company = db.get(Company, inv.company_id)
    def xe(value):
        return xml_escape("" if value is None else str(value))
    currency = xe(inv.currency)
    lines = "".join(
        f"<InvoiceLine><ID>{i+1}</ID><InvoicedQuantity unitCode=\"EA\">{xe(line.quantity)}</InvoicedQuantity>"
        f"<cbc:Description>{xe(line.description)}</cbc:Description>"
        f"<LineExtensionAmount currencyID=\"{currency}\">{xe(line.net_amount)}</LineExtensionAmount>"
        f"<TaxTotal><TaxAmount currencyID=\"{currency}\">{xe(line.tax_amount)}</TaxAmount></TaxTotal></InvoiceLine>"
        for i, line in enumerate(inv.lines))
    xml = (f"<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
           f"<Invoice xmlns=\"urn:oasis:names:specification:ubl:schema:xsd:Invoice-2\" xmlns:cac=\"urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2\" xmlns:cbc=\"urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2\">"
           f"<cbc:CustomizationID>urn:peaops:einvoice:1.0</cbc:CustomizationID>"
           f"<cbc:ID>{xe(inv.number)}</cbc:ID><cbc:IssueDate>{xe(inv.invoice_date)}</cbc:IssueDate>"
           f"<cbc:DueDate>{xe(inv.due_date)}</cbc:DueDate>"
           f"<cac:AccountingSupplierParty><cac:Party><cbc:EndpointID>{xe(inv.company_id)}</cbc:EndpointID>"
           f"<cbc:RegistrationName>{xe(company.name) if company else ''}</cbc:RegistrationName>"
           f"<cbc:RegistrationGstin>{xe(company.gstin) if company else ''}</cbc:RegistrationGstin></cac:Party></cac:AccountingSupplierParty>"
           f"<cac:AccountingCustomerParty><cac:Party><cbc:EndpointID>{xe(inv.party_id)}</cbc:EndpointID>"
           f"<cbc:RegistrationName>{xe(party.name) if party else ''}</cbc:RegistrationName></cac:Party></cac:AccountingCustomerParty>"
           f"<cac:TaxTotal><cbc:TaxAmount currencyID=\"{currency}\">{xe(inv.tax_amount)}</cbc:TaxAmount></cac:TaxTotal>"
           f"<cac:LegalMonetaryTotal><cbc:LineExtensionAmount currencyID=\"{currency}\">{xe(inv.subtotal)}</cbc:LineExtensionAmount>"
           f"<cbc:TaxExclusiveAmount currencyID=\"{currency}\">{xe(inv.subtotal)}</cbc:TaxExclusiveAmount>"
           f"<cbc:PayableAmount currencyID=\"{currency}\">{xe(inv.total_amount)}</cbc:PayableAmount></cac:LegalMonetaryTotal>"
           f"{lines}</Invoice>")
    safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(inv.number))
    return StreamingResponse(iter([xml]), media_type="application/xml",
                             headers={"Content-Disposition": f"attachment; filename=invoice-{safe_name}.xml"})

def _document_pdf_response(db: Session, obj_type: str, obj_id: int, principal: dict | None = None):
    company_obj = None
    party_obj = None
    if obj_type == 'sales_quote':
        obj = db.scalar(select(SalesQuote).options(selectinload(SalesQuote.lines)).where(SalesQuote.id == obj_id))
        doc_type = 'Sales Quote'
        party_id = obj.customer_id if obj else None
        party_label = 'Bill To'
        doc_number = obj.number if obj else ''
        issue_date = obj.quote_date if obj else ''
        due_date = obj.valid_until if obj else ''
        status = obj.status if obj else ''
        subtotal = obj.subtotal if obj else 0
        discount = obj.discount_amount if obj else 0
        tax_amount = obj.tax_amount if obj else 0
        total_amount = obj.total_amount if obj else 0
    elif obj_type == 'sales_order':
        obj = db.scalar(select(SalesOrder).options(selectinload(SalesOrder.lines)).where(SalesOrder.id == obj_id))
        doc_type = 'Sales Order'
        party_id = obj.customer_id if obj else None
        party_label = 'Bill To'
        doc_number = obj.number if obj else ''
        issue_date = obj.order_date if obj else ''
        due_date = obj.promised_date if obj else (issue_date if obj else '')
        status = obj.status if obj else ''
        subtotal = obj.subtotal if obj else 0
        discount = obj.discount_amount if obj else 0
        tax_amount = obj.tax_amount if obj else 0
        total_amount = obj.total_amount if obj else 0
    elif obj_type == 'purchase_order':
        obj = db.scalar(select(PurchaseOrder).options(selectinload(PurchaseOrder.lines)).where(PurchaseOrder.id == obj_id))
        doc_type = 'Purchase Order'
        party_id = obj.supplier_id if obj else None
        party_label = 'Ship To'
        doc_number = obj.number if obj else ''
        issue_date = obj.order_date if obj else ''
        due_date = obj.promised_date if obj else (issue_date if obj else '')
        status = obj.status if obj else ''
        subtotal = obj.subtotal if obj else 0
        discount = obj.discount_amount if obj else 0
        tax_amount = obj.tax_amount if obj else 0
        total_amount = obj.total_amount if obj else 0
    else:
        raise HTTPException(400, 'Unknown document type')
    if not obj: raise HTTPException(404, f'{doc_type} not found')
    if principal is None:
        raise HTTPException(403, "Cross-company access denied")
    require_company_access(principal, obj.company_id)
    party_obj = db.get(Party, party_id)
    if party_obj is not None and party_obj.company_id != obj.company_id:
        party_obj = None
    company_obj = db.get(Company, obj.company_id)
    lines = []
    for idx, line in enumerate(obj.lines or [], start=1):
        net = Decimal(line.quantity) * Decimal(line.unit_price) * (Decimal('1') - Decimal(getattr(line, 'discount_percent', 0) or 0) / Decimal('100'))
        lines.append([str(idx), line.description, str(line.quantity), f"{line.unit_price:.2f}", f"{line.tax_rate:.2f}", f"{net:.2f}"])
    totals = [('Subtotal', f"{subtotal:.2f}"), ('Discount', f"{discount:.2f}"), ('Tax', f"{tax_amount:.2f}"), ('Total', f"{total_amount:.2f}")]
    buf = build_document(
        company_name=company_obj.name if company_obj else 'PeaOps ERP',
        company_code=company_obj.code if company_obj else '',
        company_currency=company_obj.base_currency if company_obj else 'INR',
        party_name=party_obj.name if party_obj else 'Unknown',
        party_code=party_obj.code if party_obj else '',
        party_gstin=party_obj.gstin if party_obj else None,
        party_label=party_label,
        doc_number=doc_number,
        document_type=doc_type,
        issue_date=issue_date,
        due_date=due_date,
        status=status,
        lines=lines,
        totals=totals,
    )
    return {'buf': buf, 'file_name': f"{doc_type.replace(' ', '-').lower()}-{obj.number}.pdf", 'obj': obj, 'party': party_obj, 'company': company_obj}

@router.get("/sales-quotes/{quote_id}/pdf")
def export_quote_pdf(quote_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    info = _document_pdf_response(db, 'sales_quote', quote_id, principal)
    headers = {"Content-Disposition": f"attachment; filename={info['file_name']}"}
    return StreamingResponse(iter([info['buf'].getvalue()]), media_type="application/pdf", headers=headers)

@router.get("/sales-orders/{order_id}/pdf")
def export_order_pdf(order_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    info = _document_pdf_response(db, 'sales_order', order_id, principal)
    return StreamingResponse(iter([info['buf'].getvalue()]), media_type="application/pdf",
                             headers={"Content-Disposition": f"attachment; filename={info['file_name']}"})

@router.get("/purchase-orders/{order_id}/pdf")
def export_po_pdf(order_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    info = _document_pdf_response(db, 'purchase_order', order_id, principal)
    return StreamingResponse(iter([info['buf'].getvalue()]), media_type="application/pdf",
                             headers={"Content-Disposition": f"attachment; filename={info['file_name']}"})

@router.post("/sales-quotes/{quote_id}/send-email")
def send_quote_email(quote_id: int, data: SendInvoiceEmailRequest, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    info = _document_pdf_response(db, 'sales_quote', quote_id, principal)
    body = data.body or f"Please find attached quote {info['obj'].number}.\nTotal: {info['obj'].currency} {info['obj'].total_amount}\nValid until: {info['obj'].valid_until}\n\nRegards"
    subj = data.subject or f"Sales Quote {info['obj'].number} from PeaOps ERP"
    return send_email(db, info['company'].name, info['obj'].number, 'Quote', data.to_email, subj, body, info['buf'].getvalue(), info['file_name'])

@router.post("/sales-orders/{order_id}/send-email")
def send_order_email(order_id: int, data: SendInvoiceEmailRequest, db: Session = Depends(get_db), principal=Depends(require_permission("sales:write"))):
    info = _document_pdf_response(db, 'sales_order', order_id, principal)
    body = data.body or f"Please find attached sales order {info['obj'].number}.\nTotal: {info['obj'].currency} {info['obj'].total_amount}\n\nRegards"
    subj = data.subject or f"Sales Order {info['obj'].number}"
    return send_email(db, info['company'].name, info['obj'].number, 'Sales Order', data.to_email, subj, body, info['buf'].getvalue(), info['file_name'])

@router.post("/purchase-orders/{order_id}/send-email")
def send_po_email(order_id: int, data: SendInvoiceEmailRequest, db: Session = Depends(get_db), principal=Depends(require_permission("procurement:write"))):
    info = _document_pdf_response(db, 'purchase_order', order_id, principal)
    body = data.body or f"Please find attached purchase order {info['obj'].number}.\nTotal: {info['obj'].currency} {info['obj'].total_amount}\nPromised: {info['obj'].promised_date}\n\nRegards"
    subj = data.subject or f"Purchase Order {info['obj'].number}"
    return send_email(db, info['company'].name, info['obj'].number, 'Purchase Order', data.to_email, subj, body, info['buf'].getvalue(), info['file_name'])

@router.get("/landed-costs")
def list_landed_costs(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    return db.scalars(select(LandedCost).where(LandedCost.company_id == company_id).order_by(LandedCost.allocated_at.desc())).all()

@router.post("/landed-costs")
def create_landed_cost(data: LandedCostCreate, db: Session = Depends(get_db), principal=Depends(require_permission("data:write"))):
    require_company_access(principal, data.company_id)
    po = db.get(PurchaseOrder, data.purchase_order_id)
    if not po or po.company_id != data.company_id: raise HTTPException(404, "Purchase order not found")
    lc = LandedCost(company_id=data.company_id, purchase_order_id=data.purchase_order_id, description=data.description,
                    freight=data.freight, insurance=data.insurance, duty=data.duty, other_charges=data.other_charges)
    db.add(lc); db.add(SecurityEvent(company_id=data.company_id, event_type="landed_cost_create", username=str(principal['sub']), outcome="success", details=po.number)); db.commit(); db.refresh(lc)
    return lc

@router.post("/saved-reports/{report_id}/schedule")
def schedule_saved_report(report_id: int, schedule_cron: str = Query(min_length=5, max_length=80), delivery_email: str | None = Query(default=None, max_length=200), db: Session = Depends(get_db), principal=Depends(require_permission("reports:manage"))):
    from app.domain.cron_rules import next_cron_run
    r = db.get(SavedReport, report_id)
    if not r: raise HTTPException(404, "Report not found")
    require_company_access(principal, r.company_id)
    if delivery_email is not None and "@" not in delivery_email:
        raise HTTPException(400, "delivery_email must be a valid email address")
    try:
        r.next_run_at = next_cron_run(schedule_cron, utcnow())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    r.schedule_cron = schedule_cron
    if delivery_email is not None:
        r.delivery_email = delivery_email.strip() or None
    audit(db, "schedule", "saved_report", r.id, schedule_cron, actor=str(principal["sub"]), company_id=r.company_id)
    db.commit(); db.refresh(r)
    return {"id": r.id, "schedule_cron": r.schedule_cron, "next_run_at": r.next_run_at,
            "delivery_email": r.delivery_email}

# --- Phase 5: tenant provisioning ---
@router.post("/admin/tenants")
@router.post("/tenant/provision")
def provision_tenant(data: TenantCreate, db: Session = Depends(get_db), _principal=Depends(require_permission("super_admin:*"))):
    slug = data.slug.strip().lower()
    code = slug.upper()[:20]
    if db.scalar(select(Tenant).where(Tenant.slug == slug)) or db.scalar(select(Company).where(Company.code == code)):
        raise HTTPException(409, "Tenant slug or company code already in use")
    try:
        password_hash = hash_password(data.admin_password)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    company = Company(code=code, name=data.name.strip(), base_currency=data.base_currency.upper())
    db.add(company); db.flush()
    tenant = Tenant(company_id=company.id, slug=slug, plan=data.plan, max_users=data.max_users, region=data.region)
    role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
    db.add(role); db.flush()
    db.add_all([RolePermission(role_id=role.id, permission="admin:*"),
                RolePermission(role_id=role.id, permission="data:view")])
    admin = User(company_id=company.id, username=data.admin_username.strip().lower(),
                 display_name=data.admin_display_name, password_hash=password_hash,
                 must_change_password=True)
    db.add_all([tenant, admin]); db.flush()
    db.add(UserRole(user_id=admin.id, role_id=role.id))
    _seed_default_pipeline_stages(db, company.id)
    db.add(SecurityEvent(company_id=company.id, event_type="tenant_provision", username=admin.username,
                         outcome="success", details=f"plan={data.plan} region={data.region}"))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Tenant slug or company code already in use") from exc
    db.refresh(tenant)
    return {"id": tenant.id, "slug": tenant.slug, "company_id": company.id, "plan": tenant.plan,
            "region": tenant.region, "admin_user_id": admin.id, "admin_username": admin.username,
            "admin_must_change_password": True}
