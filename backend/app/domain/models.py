
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.timeutil import utcnow
from app.domain.rules import ageing_bucket as resolve_ageing_bucket
from app.domain.rules import allocate_balance, calculate_invoice, issue_number, validate_journal

MONEY_ZERO = Decimal("0.00")
class EntryStatus(StrEnum):
    DRAFT = "draft"
    POSTED = "posted"
    REVERSED = "reversed"
class InvoiceStatus(StrEnum):
    DRAFT = "draft"
    OPEN = "open"
    PARTIALLY_PAID = "partially_paid"
    PAID = "paid"
    VOID = "void"
class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    base_currency: Mapped[str] = mapped_column(String(3), default="INR")
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    state_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    address: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

class Group(Base):
    __tablename__ = "groups"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    companies: Mapped[list[GroupCompany]] = relationship("GroupCompany", back_populates="group", cascade="all, delete-orphan")
    members: Mapped[list[GroupMember]] = relationship("GroupMember", back_populates="group", cascade="all, delete-orphan")

class GroupCompany(Base):
    __tablename__ = "group_companies"
    __table_args__ = (UniqueConstraint("group_id", "company_id", name="uq_group_company"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), index=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    group: Mapped[Group] = relationship("Group", back_populates="companies")

class GroupMember(Base):
    __tablename__ = "group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_group_member"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    group: Mapped[Group] = relationship("Group", back_populates="members")
class Branch(Base):
    __tablename__ = "branches"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(120))
class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_account_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(160))
    account_type: Mapped[str] = mapped_column(String(30))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
class JournalEntry(Base):
    __tablename__ = "journal_entries"
    # Generated postings are idempotent at the database level. Manual journals
    # keep NULL source columns, which SQL treats as distinct in unique indexes.
    __table_args__ = (Index("uq_journal_entries_source", "company_id", "source_type", "source_id", unique=True),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    reference: Mapped[str] = mapped_column(String(60), index=True)
    description: Mapped[str] = mapped_column(String(240), default="")
    status: Mapped[str] = mapped_column(String(20), default=EntryStatus.DRAFT.value)
    posting_date: Mapped[date] = mapped_column(Date, default=date.today, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    source_type: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    source_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    reversal_of_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    lines: Mapped[list[JournalLine]] = relationship(back_populates="entry", cascade="all, delete-orphan")
    def assert_balanced(self):
        validate_journal([(line.debit, line.credit) for line in self.lines])
    def post(self):
        if self.status != EntryStatus.DRAFT.value:
            raise ValueError("Only draft journals may be posted")
        self.assert_balanced()
        self.status = EntryStatus.POSTED.value
        self.posted_at = utcnow()
class JournalLine(Base):
    __tablename__ = "journal_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[int] = mapped_column(ForeignKey("journal_entries.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    memo: Mapped[str] = mapped_column(String(240), default="")
    debit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    credit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    entry: Mapped[JournalEntry] = relationship(back_populates="lines")
class Party(Base):
    __tablename__ = "parties"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_party_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    party_type: Mapped[str] = mapped_column(String(20))
    code: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(180))
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    address: Mapped[str] = mapped_column(Text, default="")
    credit_limit: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
class Item(Base):
    __tablename__ = "items"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    sku: Mapped[str] = mapped_column(String(50), index=True)
    name: Mapped[str] = mapped_column(String(180))
    unit: Mapped[str] = mapped_column(String(20), default="EA")
    hsn_code: Mapped[str] = mapped_column(String(10), default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
class Warehouse(Base):
    __tablename__ = "warehouses"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(160))
class FiscalPeriod(Base):
    __tablename__ = "fiscal_periods"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_period_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(80))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="open")
    def validate_dates(self):
        if self.end_date < self.start_date:
            raise ValueError("Fiscal period end date cannot precede start date")
class NumberSequence(Base):
    __tablename__ = "number_sequences"
    __table_args__ = (UniqueConstraint("company_id", "document_type", name="uq_sequence_company_document"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    document_type: Mapped[str] = mapped_column(String(30))
    prefix: Mapped[str] = mapped_column(String(20), default="")
    next_number: Mapped[int] = mapped_column(default=1)
    padding: Mapped[int] = mapped_column(default=5)
    def issue(self) -> str:
        value, self.next_number = issue_number(self.prefix, self.next_number, self.padding)
        return value
class BankAccount(Base):
    __tablename__ = "bank_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(120))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    gl_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (UniqueConstraint("company_id", "invoice_type", "number", name="uq_invoice_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    party_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), index=True)
    invoice_type: Mapped[str] = mapped_column(String(10))
    number: Mapped[str] = mapped_column(String(40), index=True)
    invoice_date: Mapped[date] = mapped_column(Date, default=date.today)
    due_date: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    paid_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    status: Mapped[str] = mapped_column(String(20), default=InvoiceStatus.DRAFT.value)
    description: Mapped[str] = mapped_column(String(240), default="")
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list[InvoiceLine]] = relationship(back_populates="invoice", cascade="all, delete-orphan")
    allocations: Mapped[list[PaymentAllocation]] = relationship(back_populates="invoice")
    @property
    def base_amount(self) -> Decimal:
        return (Decimal(self.total_amount or 0) * Decimal(self.exchange_rate or 1)).quantize(Decimal("0.01"))
    @property
    def outstanding(self) -> Decimal:
        return max(Decimal(self.total_amount or 0) - Decimal(self.paid_amount or 0), MONEY_ZERO)
    def recalculate(self):
        self.subtotal, self.tax_amount, self.total_amount = calculate_invoice(
            [(line.quantity, line.unit_price, line.tax_rate) for line in self.lines]
        )
    def post(self):
        if self.status != InvoiceStatus.DRAFT.value:
            raise ValueError("Only draft invoices may be posted")
        if self.due_date < self.invoice_date:
            raise ValueError("Invoice due date cannot precede invoice date")
        self.recalculate()
        self.status = InvoiceStatus.OPEN.value
    def allocate(self, amount: Decimal):
        amount = Decimal(amount)
        if self.status not in {InvoiceStatus.OPEN.value, InvoiceStatus.PARTIALLY_PAID.value}:
            raise ValueError("Only open invoices accept allocations")
        self.paid_amount, _, self.status = allocate_balance(self.total_amount, self.paid_amount, amount)
    def ageing_bucket(self, as_of: date) -> str:
        return resolve_ageing_bucket(self.due_date, as_of, self.outstanding)
class InvoiceLine(Base):
    __tablename__ = "invoice_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("1"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    invoice: Mapped[Invoice] = relationship(back_populates="lines")
    @property
    def net_amount(self) -> Decimal:
        return (Decimal(self.quantity) * Decimal(self.unit_price)).quantize(Decimal("0.01"))
    @property
    def tax_amount(self) -> Decimal:
        return (self.net_amount * Decimal(self.tax_rate) / Decimal("100")).quantize(Decimal("0.01"))
class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    party_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), index=True)
    bank_account_id: Mapped[int | None] = mapped_column(ForeignKey("bank_accounts.id"), nullable=True)
    payment_type: Mapped[str] = mapped_column(String(10))
    reference: Mapped[str] = mapped_column(String(60), index=True)
    payment_date: Mapped[date] = mapped_column(Date, default=date.today)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    unallocated_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    exchange_rate: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("1"))
    tds_section: Mapped[str] = mapped_column(String(20), default="")
    tds_rate_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    tds_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    challan_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="posted")
    allocations: Mapped[list[PaymentAllocation]] = relationship(back_populates="payment", cascade="all, delete-orphan")
    @property
    def base_amount(self) -> Decimal:
        return (Decimal(self.amount or 0) * Decimal(self.exchange_rate or 1)).quantize(Decimal("0.01"))
    def allocate(self, invoice: Invoice, amount: Decimal):
        amount = Decimal(amount)
        if amount > Decimal(self.unallocated_amount):
            raise ValueError("Allocation exceeds unallocated payment amount")
        invoice.allocate(amount)
        self.unallocated_amount = Decimal(self.unallocated_amount) - amount
        self.allocations.append(PaymentAllocation(invoice=invoice, amount=amount))
class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"
    id: Mapped[int] = mapped_column(primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    payment: Mapped[Payment] = relationship(back_populates="allocations")
    invoice: Mapped[Invoice] = relationship(back_populates="allocations")
class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id", ondelete="SET NULL"), nullable=True, index=True)
    event_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="system")
    action: Mapped[str] = mapped_column(String(80))
    entity_type: Mapped[str] = mapped_column(String(80))
    entity_id: Mapped[str] = mapped_column(String(80))
    details: Mapped[str] = mapped_column(Text, default="")
class PriceList(Base):
    __tablename__ = "price_lists"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_price_list_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(120))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    valid_from: Mapped[date] = mapped_column(Date)
    valid_until: Mapped[date] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    lines: Mapped[list[PriceListLine]] = relationship(back_populates="price_list", cascade="all, delete-orphan")
class PriceListLine(Base):
    __tablename__ = "price_list_lines"
    __table_args__ = (UniqueConstraint("price_list_id", "item_id", name="uq_price_list_item"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    price_list_id: Mapped[int] = mapped_column(ForeignKey("price_lists.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    price_list: Mapped[PriceList] = relationship(back_populates="lines")
class SalesQuote(Base):
    __tablename__ = "sales_quotes"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_quote_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    quote_date: Mapped[date] = mapped_column(Date, default=date.today)
    valid_until: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list[SalesQuoteLine]] = relationship(back_populates="quote", cascade="all, delete-orphan")
    def recalculate(self):
        from app.domain.sales_rules import total_document
        self.subtotal, self.discount_amount, _, self.tax_amount, self.total_amount = total_document(
            [(x.quantity, x.unit_price, x.discount_percent, x.tax_rate) for x in self.lines]
        )
    def send(self):
        if self.status != "draft": raise ValueError("Only draft quotations may be sent")
        self.recalculate(); self.status = "sent"
class SalesQuoteLine(Base):
    __tablename__ = "sales_quote_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("sales_quotes.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    quote: Mapped[SalesQuote] = relationship(back_populates="lines")
class SalesOrder(Base):
    __tablename__ = "sales_orders"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_order_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), index=True)
    quote_id: Mapped[int | None] = mapped_column(ForeignKey("sales_quotes.id"), nullable=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    order_date: Mapped[date] = mapped_column(Date, default=date.today)
    promised_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list[SalesOrderLine]] = relationship(back_populates="order", cascade="all, delete-orphan")
    def recalculate(self):
        from app.domain.sales_rules import total_document
        self.subtotal, self.discount_amount, _, self.tax_amount, self.total_amount = total_document(
            [(x.quantity, x.unit_price, x.discount_percent, x.tax_rate) for x in self.lines]
        )
class SalesOrderLine(Base):
    __tablename__ = "sales_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    order: Mapped[SalesOrder] = relationship(back_populates="lines")


class PurchaseRequest(Base):
    __tablename__ = "purchase_requests"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_pr_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    request_date: Mapped[date] = mapped_column(Date, default=date.today)
    required_date: Mapped[date] = mapped_column(Date)
    requester: Mapped[str] = mapped_column(String(120), default="system")
    department: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    justification: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list[PurchaseRequestLine]] = relationship(back_populates="request", cascade="all, delete-orphan")

    def submit(self):
        if self.status != "draft": raise ValueError("Only draft purchase requests may be submitted")
        if not self.lines: raise ValueError("Purchase request requires at least one line")
        self.status = "submitted"


class PurchaseRequestLine(Base):
    __tablename__ = "purchase_request_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("purchase_requests.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    estimated_unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    request: Mapped[PurchaseRequest] = relationship(back_populates="lines")


class RequestForQuote(Base):
    __tablename__ = "request_for_quotes"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_rfq_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    purchase_request_id: Mapped[int | None] = mapped_column(ForeignKey("purchase_requests.id"), nullable=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    rfq_date: Mapped[date] = mapped_column(Date, default=date.today)
    response_due: Mapped[date] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list[RequestForQuoteLine]] = relationship(back_populates="rfq", cascade="all, delete-orphan")
    supplier_quotes: Mapped[list[SupplierQuote]] = relationship(back_populates="rfq")

    def issue(self):
        if self.status != "draft": raise ValueError("Only draft RFQs may be issued")
        if not self.lines: raise ValueError("RFQ requires at least one line")
        self.status = "issued"


class RequestForQuoteLine(Base):
    __tablename__ = "request_for_quote_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    rfq_id: Mapped[int] = mapped_column(ForeignKey("request_for_quotes.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    rfq: Mapped[RequestForQuote] = relationship(back_populates="lines")


class SupplierQuote(Base):
    __tablename__ = "supplier_quotes"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_supplier_quote_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    rfq_id: Mapped[int] = mapped_column(ForeignKey("request_for_quotes.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    quote_date: Mapped[date] = mapped_column(Date, default=date.today)
    valid_until: Mapped[date] = mapped_column(Date)
    promised_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    status: Mapped[str] = mapped_column(String(20), default="received")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    rfq: Mapped[RequestForQuote] = relationship(back_populates="supplier_quotes")
    lines: Mapped[list[SupplierQuoteLine]] = relationship(back_populates="quote", cascade="all, delete-orphan")

    def recalculate(self):
        from app.domain.procurement_rules import total_purchase_document
        self.subtotal, self.discount_amount, _, self.tax_amount, self.total_amount = total_purchase_document(
            [(x.quantity, x.unit_price, x.discount_percent, x.tax_rate) for x in self.lines]
        )


class SupplierQuoteLine(Base):
    __tablename__ = "supplier_quote_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    quote_id: Mapped[int] = mapped_column(ForeignKey("supplier_quotes.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    quote: Mapped[SupplierQuote] = relationship(back_populates="lines")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_po_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("parties.id"), index=True)
    supplier_quote_id: Mapped[int | None] = mapped_column(ForeignKey("supplier_quotes.id"), nullable=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    order_date: Mapped[date] = mapped_column(Date, default=date.today)
    promised_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    status: Mapped[str] = mapped_column(String(24), default="draft")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list[PurchaseOrderLine]] = relationship(back_populates="order", cascade="all, delete-orphan")
    receipts: Mapped[list[GoodsReceipt]] = relationship(back_populates="order")

    def recalculate(self):
        from app.domain.procurement_rules import total_purchase_document
        self.subtotal, self.discount_amount, _, self.tax_amount, self.total_amount = total_purchase_document(
            [(x.quantity, x.unit_price, x.discount_percent, x.tax_rate) for x in self.lines]
        )

    def confirm(self):
        if self.status != "draft": raise ValueError("Only draft purchase orders may be confirmed")
        self.recalculate(); self.status = "confirmed"


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    description: Mapped[str] = mapped_column(String(240))
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    received_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    discount_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(7, 4), default=MONEY_ZERO)
    order: Mapped[PurchaseOrder] = relationship(back_populates="lines")


class GoodsReceipt(Base):
    __tablename__ = "goods_receipts"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_receipt_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    receipt_date: Mapped[date] = mapped_column(Date, default=date.today)
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="posted")
    notes: Mapped[str] = mapped_column(Text, default="")
    order: Mapped[PurchaseOrder] = relationship(back_populates="receipts")
    lines: Mapped[list[GoodsReceiptLine]] = relationship(back_populates="receipt", cascade="all, delete-orphan")


class GoodsReceiptLine(Base):
    __tablename__ = "goods_receipt_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    receipt_id: Mapped[int] = mapped_column(ForeignKey("goods_receipts.id"), index=True)
    purchase_order_line_id: Mapped[int] = mapped_column(ForeignKey("purchase_order_lines.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    receipt: Mapped[GoodsReceipt] = relationship(back_populates="lines")


class InventoryPolicy(Base):
    __tablename__ = "inventory_policies"
    __table_args__ = (UniqueConstraint("company_id", "item_id", "warehouse_id", name="uq_inventory_policy"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    tracking_mode: Mapped[str] = mapped_column(String(20), default="none")
    costing_method: Mapped[str] = mapped_column(String(20), default="weighted_average")
    reorder_point: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    reorder_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    allow_negative: Mapped[bool] = mapped_column(Boolean, default=False)


class InventoryBalance(Base):
    __tablename__ = "inventory_balances"
    __table_args__ = (UniqueConstraint("company_id", "item_id", "warehouse_id", name="uq_inventory_balance"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    on_hand_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    reserved_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    average_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    inventory_value: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    @property
    def available_quantity(self):
        return Decimal(self.on_hand_quantity) - Decimal(self.reserved_quantity)


class InventoryLot(Base):
    __tablename__ = "inventory_lots"
    __table_args__ = (UniqueConstraint("company_id", "item_id", "warehouse_id", "lot_number",
                                       name="uq_inventory_lot_scope_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    lot_number: Mapped[str] = mapped_column(String(80))
    initial_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    remaining_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class InventoryCycleCount(Base):
    __tablename__ = "inventory_cycle_counts"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    count_date: Mapped[date] = mapped_column(Date, index=True)
    system_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    counted_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    variance_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    variance_value: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    movement_id: Mapped[int | None] = mapped_column(
        ForeignKey("inventory_movements.id", ondelete="SET NULL"), nullable=True)
    counted_by: Mapped[str] = mapped_column(String(120), default="system")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class InventoryMovement(Base):
    __tablename__ = "inventory_movements"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    movement_type: Mapped[str] = mapped_column(String(30), index=True)
    movement_date: Mapped[date] = mapped_column(Date, default=date.today, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    signed_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    movement_value: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    reference_type: Mapped[str] = mapped_column(String(40), default="manual")
    reference_id: Mapped[str] = mapped_column(String(80), default="")
    lot_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    serial_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StockTransfer(Base):
    __tablename__ = "stock_transfers"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_transfer_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    transfer_date: Mapped[date] = mapped_column(Date, default=date.today)
    source_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    destination_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    notes: Mapped[str] = mapped_column(Text, default="")
    lines: Mapped[list[StockTransferLine]] = relationship(back_populates="transfer", cascade="all, delete-orphan")


class StockTransferLine(Base):
    __tablename__ = "stock_transfer_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    transfer_id: Mapped[int] = mapped_column(ForeignKey("stock_transfers.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    lot_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    serial_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    transfer: Mapped[StockTransfer] = relationship(back_populates="lines")


class IntegrationEvent(Base):
    __tablename__ = "integration_events"
    __table_args__ = (UniqueConstraint("company_id", "idempotency_key", name="uq_integration_idempotency"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(120), index=True)
    process_type: Mapped[str] = mapped_column(String(40), index=True)
    source_type: Mapped[str] = mapped_column(String(50))
    source_id: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), default="processing")
    result_type: Mapped[str] = mapped_column(String(50), default="")
    result_id: Mapped[str] = mapped_column(String(80), default="")
    details: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class PeaworkConnection(Base):
    """One configured PeaWork HRMS org mapped to one PeaOps company.

    The HRMS bearer token is never stored here: ``credential_env`` names the
    environment variable that supplies it at request time.
    """
    __tablename__ = "peawork_connections"
    __table_args__ = (UniqueConstraint("company_id", name="uq_peawork_connection_company"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    base_url: Mapped[str] = mapped_column(String(255))
    organization_id: Mapped[str] = mapped_column(String(80))
    credential_env: Mapped[str] = mapped_column(String(120))
    salary_expense_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    statutory_payable_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    employer_statutory_expense_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    employer_statutory_payable_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    salary_clearing_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    expense_expense_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    expense_payable_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    account_mappings_json: Mapped[str] = mapped_column(Text, default="{}")
    expense_category_mappings_json: Mapped[str] = mapped_column(Text, default="{}")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DocumentLink(Base):
    __tablename__ = "document_links"
    __table_args__ = (UniqueConstraint("company_id", "source_type", "source_id", "target_type", "target_id", name="uq_document_link"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    source_type: Mapped[str] = mapped_column(String(50), index=True)
    source_id: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[str] = mapped_column(String(50), index=True)
    target_id: Mapped[str] = mapped_column(String(80), index=True)
    relationship: Mapped[str] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PostingProfile(Base):
    __tablename__ = "posting_profiles"
    __table_args__ = (UniqueConstraint("company_id", "profile_type", name="uq_posting_profile"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    profile_type: Mapped[str] = mapped_column(String(30))
    receivable_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    payable_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    revenue_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    inventory_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    cogs_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    expense_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    asset_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    accumulated_depreciation_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    depreciation_expense_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    sales_returns_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    clearing_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    fx_gain_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    fx_loss_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    bank_fee_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    tax_withheld_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)


class SalesDelivery(Base):
    __tablename__ = "sales_deliveries"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_delivery_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    sales_order_id: Mapped[int] = mapped_column(ForeignKey("sales_orders.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    delivery_date: Mapped[date] = mapped_column(Date, default=date.today)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    notes: Mapped[str] = mapped_column(Text, default="")
    lines: Mapped[list[SalesDeliveryLine]] = relationship(back_populates="delivery", cascade="all, delete-orphan")


class SalesDeliveryLine(Base):
    __tablename__ = "sales_delivery_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("sales_deliveries.id"), index=True)
    sales_order_line_id: Mapped[int] = mapped_column(ForeignKey("sales_order_lines.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    delivery: Mapped[SalesDelivery] = relationship(back_populates="lines")


class SupplierInvoiceMatch(Base):
    __tablename__ = "supplier_invoice_matches"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    status: Mapped[str] = mapped_column(String(30), default="pending")
    quantity_variance: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("0"))
    price_variance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    details: Mapped[str] = mapped_column(Text, default="")
    matched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LandedCost(Base):
    __tablename__ = "landed_costs"
    __table_args__ = (UniqueConstraint("company_id", "purchase_order_id", name="uq_landed_cost_company_po"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    description: Mapped[str] = mapped_column(String(240), default="")
    freight: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    insurance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    duty: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    other_charges: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    allocated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SavedReport(Base):
    __tablename__ = "saved_reports"
    __table_args__ = (UniqueConstraint("company_id", "name", name="uq_saved_report_company_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    report_type: Mapped[str] = mapped_column(String(40), index=True)
    parameters_json: Mapped[str] = mapped_column(Text, default="{}")
    owner: Mapped[str] = mapped_column(String(120), default="system")
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    schedule_cron: Mapped[str | None] = mapped_column(String(80), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    delivery_email: Mapped[str | None] = mapped_column(String(200), nullable=True)


class ReportRun(Base):
    __tablename__ = "report_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    saved_report_id: Mapped[int | None] = mapped_column(ForeignKey("saved_reports.id"), nullable=True)
    report_type: Mapped[str] = mapped_column(String(40), index=True)
    parameters_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="completed")
    row_count: Mapped[int] = mapped_column(default=0)
    generated_by: Mapped[str] = mapped_column(String(120), default="system")
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    delivery_status: Mapped[str] = mapped_column(String(20), default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DataQualityFinding(Base):
    __tablename__ = "data_quality_findings"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    finding_type: Mapped[str] = mapped_column(String(50), index=True)
    severity: Mapped[str] = mapped_column(String(20), default="warning")
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="open")
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("company_id", "username", name="uq_user_company_username"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    username: Mapped[str] = mapped_column(String(120), index=True)
    display_name: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(300))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_login_count: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    mfa_secret: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_role_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(80), index=True)
    name: Mapped[str] = mapped_column(String(120))
    system_role: Mapped[bool] = mapped_column(Boolean, default=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    __table_args__ = (UniqueConstraint("role_id", "permission", name="uq_role_permission"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"), index=True)
    permission: Mapped[str] = mapped_column(String(120), index=True)


class UserRole(Base):
    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_id", name="uq_user_role"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role_id: Mapped[int] = mapped_column(ForeignKey("roles.id"), index=True)


class SecurityEvent(Base):
    __tablename__ = "security_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(80), index=True)
    username: Mapped[str] = mapped_column(String(120), default="")
    outcome: Mapped[str] = mapped_column(String(20))
    details: Mapped[str] = mapped_column(Text, default="")
    event_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    token_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ApprovalRecord(Base):
    __tablename__ = "approval_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    entity_type: Mapped[str] = mapped_column(String(50), index=True)
    entity_id: Mapped[str] = mapped_column(String(80), index=True)
    action: Mapped[str] = mapped_column(String(50))
    requested_by: Mapped[str] = mapped_column(String(80))
    approved_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    reason: Mapped[str] = mapped_column(Text, default="")
    version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    entity_type: Mapped[str] = mapped_column(String(50), index=True)
    entity_id: Mapped[str] = mapped_column(String(80), index=True)
    filename: Mapped[str] = mapped_column(String(240))
    file_path: Mapped[str] = mapped_column(String(500))
    content_type: Mapped[str] = mapped_column(String(120), default="application/octet-stream")
    uploaded_by: Mapped[str] = mapped_column(String(120), default="system")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class BankReconciliation(Base):
    __tablename__ = "bank_reconciliations"
    __table_args__ = (UniqueConstraint("company_id", "bank_account_id", "statement_date", name="uq_bank_recon"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"), index=True)
    statement_date: Mapped[date] = mapped_column(Date)
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    closing_balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Currency(Base):
    __tablename__ = "currencies"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_currency_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(3), index=True)
    name: Mapped[str] = mapped_column(String(80))
    symbol: Mapped[str] = mapped_column(String(10), default="")
    decimal_places: Mapped[int] = mapped_column(default=2)
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class ExchangeRate(Base):
    __tablename__ = "exchange_rates"
    __table_args__ = (UniqueConstraint("company_id", "from_currency", "to_currency", "effective_date", name="uq_exchange_rate_company_pair_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    from_currency: Mapped[str] = mapped_column(String(3), index=True)
    to_currency: Mapped[str] = mapped_column(String(3), index=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(18, 6))
    effective_date: Mapped[date] = mapped_column(Date, index=True)
    source: Mapped[str] = mapped_column(String(80), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("company_id", "name", "account_id", "period_start", name="uq_budget_company_name_account_period"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    cost_center: Mapped[str] = mapped_column(String(60), default="")
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    alert_threshold: Mapped[int] = mapped_column(default=80)
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BankStatementLine(Base):
    __tablename__ = "bank_statement_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    bank_account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"), index=True)
    reconciliation_id: Mapped[int | None] = mapped_column(ForeignKey("bank_reconciliations.id"), nullable=True, index=True)
    statement_date: Mapped[date] = mapped_column(Date, index=True)
    description: Mapped[str] = mapped_column(String(240))
    reference: Mapped[str] = mapped_column(String(80), default="")
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    direction: Mapped[str] = mapped_column(String(10), default="credit")
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    status: Mapped[str] = mapped_column(String(20), default="unmatched", index=True)
    matched_journal_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    confidence: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class CreditDebitNote(Base):
    __tablename__ = "credit_debit_notes"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_credit_debit_note_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    source_invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"), nullable=True, index=True)
    note_type: Mapped[str] = mapped_column(String(10), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    note_date: Mapped[date] = mapped_column(Date, default=date.today)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    journal_entry_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    reversal_journal_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class FixedAsset(Base):
    __tablename__ = "fixed_assets"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_fixed_asset_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(60), default="")
    purchase_date: Mapped[date] = mapped_column(Date)
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    salvage_value: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    useful_life_months: Mapped[int] = mapped_column(default=60)
    depreciation_method: Mapped[str] = mapped_column(String(20), default="straight_line")
    accumulated_depreciation: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    status: Mapped[str] = mapped_column(String(20), default="active")
    asset_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    accumulated_depreciation_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    depreciation_expense_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    impairment_loss: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    disposal_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    disposal_proceeds: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    disposal_journal_id: Mapped[int | None] = mapped_column(ForeignKey("journal_entries.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Lead(Base):
    __tablename__ = "leads"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(60), default="")
    status: Mapped[str] = mapped_column(String(20), default="new")
    owner: Mapped[str] = mapped_column(String(120), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PipelineStage(Base):
    __tablename__ = "pipeline_stages"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=sa.text('1'))
    default_probability: Mapped[int] = mapped_column(Integer(), nullable=False, server_default=sa.text('10'))
    is_won: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=sa.false())
    is_lost: Mapped[bool] = mapped_column(Boolean(), nullable=False, server_default=sa.false())


class Opportunity(Base):
    __tablename__ = "opportunities"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("parties.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(160))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    expected_close: Mapped[date | None] = mapped_column(Date, nullable=True)
    pipeline_stage_id: Mapped[int | None] = mapped_column(
        ForeignKey("pipeline_stages.id", ondelete="SET NULL"), nullable=True, index=True)
    stage: Mapped[str] = mapped_column(String(40), default="prospecting")
    probability: Mapped[int] = mapped_column(Integer(), default=10)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Tenant(Base):
    __tablename__ = "tenants"
    __table_args__ = (UniqueConstraint("company_id", name="uq_tenant_company"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    plan: Mapped[str] = mapped_column(String(30), default="starter")
    status: Mapped[str] = mapped_column(String(20), default="active")
    max_users: Mapped[int] = mapped_column(default=50)
    billing_customer_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    region: Mapped[str] = mapped_column(String(40), default="in-central-1")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("leads.id"), nullable=True, index=True)
    opportunity_id: Mapped[int | None] = mapped_column(ForeignKey("opportunities.id"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimated_hours: Mapped[int] = mapped_column(Integer(), default=0)
    status: Mapped[str] = mapped_column(String(20), default="open")
    assigned_to: Mapped[str] = mapped_column(String(120), default="system")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SmtpSetting(Base):
    __tablename__ = "smtp_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    host: Mapped[str] = mapped_column(String(300), default="")
    port: Mapped[int] = mapped_column(default=587)
    username: Mapped[str] = mapped_column(String(300), default="")
    password: Mapped[str] = mapped_column(String(1000), default="")
    from_address: Mapped[str] = mapped_column(String(300), default="")
    use_tls: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SsoSetting(Base):
    __tablename__ = "sso_settings"
    id: Mapped[int] = mapped_column(primary_key=True)
    issuer: Mapped[str] = mapped_column(String(500), default="")
    client_id: Mapped[str] = mapped_column(String(200), default="")
    client_secret: Mapped[str] = mapped_column(String(500), default="")
    redirect_uri: Mapped[str] = mapped_column(String(500), default="")
    scopes: Mapped[str] = mapped_column(String(200), default="openid profile email")
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), nullable=True, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(20), default="in_app")
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="unread")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class BillOfMaterial(Base):
    __tablename__ = "bill_of_materials"
    __table_args__ = (UniqueConstraint("company_id", "item_id", "revision", name="uq_bom_company_item_revision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    revision: Mapped[int] = mapped_column(default=1)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    lines: Mapped[list[BillOfMaterialLine]] = relationship(back_populates="bom", cascade="all, delete-orphan")


class BillOfMaterialLine(Base):
    __tablename__ = "bill_of_material_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    bom_id: Mapped[int] = mapped_column(ForeignKey("bill_of_materials.id"), index=True)
    component_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("1"))
    bom: Mapped[BillOfMaterial] = relationship(back_populates="lines")


class WorkOrder(Base):
    __tablename__ = "work_orders"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_work_order_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    bom_id: Mapped[int] = mapped_column(ForeignKey("bill_of_materials.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    planned_date: Mapped[date] = mapped_column(Date)
    scheduled_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    completed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), default=Decimal("1"))
    wip_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_project_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(180))
    description: Mapped[str] = mapped_column(Text, default="")
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="planning")
    budget: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    tasks: Mapped[list[ProjectTask]] = relationship(back_populates="project", cascade="all, delete-orphan")


class ProjectTask(Base):
    __tablename__ = "project_tasks"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(Text, default="")
    order: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    assigned_to: Mapped[str] = mapped_column(String(120), default="")
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimated_hours: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    actual_hours: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    project: Mapped[Project] = relationship(back_populates="tasks")


class ProjectMilestone(Base):
    __tablename__ = "project_milestones"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    achieved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MaintenanceAsset(Base):
    __tablename__ = "maintenance_assets"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_asset_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(60), default="")
    purchase_date: Mapped[date] = mapped_column(Date)
    warranty_expiry: Mapped[date | None] = mapped_column(Date, nullable=True)
    location: Mapped[str] = mapped_column(String(120), default="")
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class MaintenanceWorkOrder(Base):
    __tablename__ = "maintenance_work_orders"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_mwo_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("maintenance_assets.id"), index=True)
    requested_by: Mapped[str] = mapped_column(String(120), default="")
    work_description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")
    priority: Mapped[str] = mapped_column(String(20), default="medium")
    requested_date: Mapped[date] = mapped_column(Date, default=date.today)
    completed_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LedgerConsolidation(Base):
    __tablename__ = "ledger_consolidations"
    __table_args__ = (UniqueConstraint("company_id", "period_start", "period_end", name="uq_consolidation_company_period"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    consolidated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TreasuryAccount(Base):
    __tablename__ = "treasury_accounts"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_treasury_account_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(160))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    account_type: Mapped[str] = mapped_column(String(30), default="bank")
    bank_account_id: Mapped[int | None] = mapped_column(ForeignKey("bank_accounts.id"), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ---- HR, payroll and project timesheets ----
class Department(Base):
    __tablename__ = "hr_departments"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_hr_department_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(160))
    parent_department_id: Mapped[int | None] = mapped_column(ForeignKey("hr_departments.id"), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Designation(Base):
    __tablename__ = "hr_designations"
    __table_args__ = (UniqueConstraint("company_id", "code", name="uq_hr_designation_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    code: Mapped[str] = mapped_column(String(30), index=True)
    name: Mapped[str] = mapped_column(String(160))
    level: Mapped[str] = mapped_column(String(30), default="individual_contributor")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Employee(Base):
    __tablename__ = "hr_employees"
    __table_args__ = (UniqueConstraint("company_id", "employee_code", name="uq_hr_employee_company_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    employee_code: Mapped[str] = mapped_column(String(30), index=True)
    first_name: Mapped[str] = mapped_column(String(120))
    last_name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    department_id: Mapped[int | None] = mapped_column(ForeignKey("hr_departments.id"), nullable=True)
    designation_id: Mapped[int | None] = mapped_column(ForeignKey("hr_designations.id"), nullable=True)
    joining_date: Mapped[date] = mapped_column(Date, default=date.today)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    pan: Mapped[str | None] = mapped_column(String(10), nullable=True)
    uan: Mapped[str | None] = mapped_column(String(12), nullable=True)
    pf_applicable: Mapped[bool] = mapped_column(Boolean, default=True)
    esi_applicable: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Attendance(Base):
    __tablename__ = "hr_attendance"
    __table_args__ = (UniqueConstraint("company_id", "employee_id", "work_date", name="uq_hr_attendance_company_employee_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(20), default="present")
    hours: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=Decimal("8"))
    check_in: Mapped[str | None] = mapped_column(String(10), nullable=True)
    check_out: Mapped[str | None] = mapped_column(String(10), nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LeaveBalance(Base):
    __tablename__ = "hr_leave_balances"
    __table_args__ = (UniqueConstraint("company_id", "employee_id", "leave_type", "year", name="uq_hr_leave_balance_company_employee_type_year"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    leave_type: Mapped[str] = mapped_column(String(30), index=True)
    year: Mapped[int] = mapped_column(index=True)
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=MONEY_ZERO)
    used: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=MONEY_ZERO)
    balance: Mapped[Decimal] = mapped_column(Numeric(6, 2), default=MONEY_ZERO)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class LeaveRequest(Base):
    __tablename__ = "hr_leave_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    leave_type: Mapped[str] = mapped_column(String(30), index=True)
    from_date: Mapped[date] = mapped_column(Date)
    to_date: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    applied_on: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)


class SalaryStructure(Base):
    __tablename__ = "hr_salary_structures"
    __table_args__ = (UniqueConstraint("company_id", "employee_id", name="uq_hr_salary_structure_company_employee"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    effective_from: Mapped[date] = mapped_column(Date, default=date.today)
    basic: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    hra: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    conveyance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    special_allowance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    other_allowances: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    pf_applicable: Mapped[bool] = mapped_column(Boolean, default=True)
    esi_applicable: Mapped[bool] = mapped_column(Boolean, default=False)
    professional_tax: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    income_tax: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class PayrollRun(Base):
    __tablename__ = "hr_payroll_runs"
    __table_args__ = (UniqueConstraint("company_id", "period_start", "period_end", name="uq_hr_payroll_run_company_period"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    period_label: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    generated_by: Mapped[str] = mapped_column(String(120), default="system")
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    employee_count: Mapped[int] = mapped_column(default=0)
    total_gross: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_deductions: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_net: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)


class Payslip(Base):
    __tablename__ = "hr_payslips"
    __table_args__ = (UniqueConstraint("payroll_run_id", "employee_id", name="uq_hr_payslip_run_employee"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    payroll_run_id: Mapped[int] = mapped_column(ForeignKey("hr_payroll_runs.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    period_label: Mapped[str] = mapped_column(String(20), index=True)
    basic: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    hra: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    conveyance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    special_allowance: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    other_allowances: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    gross: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    pf_employee: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    pf_employer: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    esi_employee: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    esi_employer: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    professional_tax: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    income_tax: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    total_deductions: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    net_pay: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    components_json: Mapped[str] = mapped_column(Text, default="{}")
    status: Mapped[str] = mapped_column(String(20), default="generated")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ExpenseClaim(Base):
    __tablename__ = "hr_expense_claims"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("hr_employees.id"), index=True)
    claim_date: Mapped[date] = mapped_column(Date, default=date.today)
    category: Mapped[str] = mapped_column(String(60), default="general")
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ProjectTimeEntry(Base):
    __tablename__ = "project_time_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("hr_employees.id"), nullable=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("project_tasks.id"), nullable=True)
    work_date: Mapped[date] = mapped_column(Date, index=True)
    hours: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    description: Mapped[str] = mapped_column(Text, default="")
    billable: Mapped[bool] = mapped_column(Boolean, default=True)
    hourly_rate: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    hourly_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EInvoiceRecord(Base):
    __tablename__ = "e_invoice_records"
    __table_args__ = (UniqueConstraint("company_id", "invoice_id", name="uq_e_invoice_company_invoice"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="")
    irn: Mapped[str | None] = mapped_column(String(80), nullable=True)
    ack_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ack_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    signed_qr_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str] = mapped_column(Text, default="")
    registered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class EWayBillRecord(Base):
    __tablename__ = "eway_bill_records"
    __table_args__ = (UniqueConstraint("company_id", "delivery_id", name="uq_eway_company_delivery"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    delivery_id: Mapped[int] = mapped_column(ForeignKey("sales_deliveries.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    ewb_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    valid_up_to: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    generated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class TdsRate(Base):
    __tablename__ = "tds_rates"
    __table_args__ = (UniqueConstraint("company_id", "section", name="uq_tds_rate_company_section"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    section: Mapped[str] = mapped_column(String(20))
    rate_pct: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    threshold_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=MONEY_ZERO)
    nature_of_payment: Mapped[str] = mapped_column(Text, default="")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ServiceTicket(Base):
    __tablename__ = "service_tickets"
    __table_args__ = (UniqueConstraint("company_id", "number", name="uq_service_ticket_company_number"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    number: Mapped[str] = mapped_column(String(40), index=True)
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(60), default="general")
    priority: Mapped[str] = mapped_column(String(20), default="medium", index=True)
    status: Mapped[str] = mapped_column(String(20), default="open", index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("parties.id"), nullable=True, index=True)
    assigned_to: Mapped[str] = mapped_column(String(120), default="")
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    sla_response_due: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sla_resolution_due: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_response_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    comments: Mapped[list[ServiceTicketComment]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan")


class ServiceTicketComment(Base):
    __tablename__ = "service_ticket_comments"
    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("service_tickets.id", ondelete="CASCADE"), index=True)
    author: Mapped[str] = mapped_column(String(120), default="system")
    body: Mapped[str] = mapped_column(Text)
    internal: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    ticket: Mapped[ServiceTicket] = relationship(back_populates="comments")


class KnowledgeArticle(Base):
    __tablename__ = "knowledge_articles"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    title: Mapped[str] = mapped_column(String(200), index=True)
    body: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(60), default="general", index=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    author: Mapped[str] = mapped_column(String(120), default="system")
    view_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class TicketFeedback(Base):
    __tablename__ = "ticket_feedback"
    __table_args__ = (UniqueConstraint("ticket_id", name="uq_ticket_feedback_ticket"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("service_tickets.id", ondelete="CASCADE"), index=True)
    rating: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(120), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
