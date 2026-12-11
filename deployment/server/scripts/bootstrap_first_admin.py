"""Bootstrap the first company + platform superadmin for a clean production install.

Used by install.sh / install.ps1 when SEED_DEMO is off. Without this step a
non-demo install produced an empty system: the generated
PEAOPS_SUPERADMIN_* values in .env.production were never consumed, because
superadmin creation lived only inside the demo seed.

Environment:
  PEAOPS_SUPERADMIN_USERNAME   (required, default "superadmin")
  PEAOPS_SUPERADMIN_PASSWORD   (required)
  PEAOPS_FIRST_COMPANY_CODE     (default "ACME")
  PEAOPS_FIRST_COMPANY_NAME     (default "Acme Pvt Ltd")
  PEAOPS_FIRST_COMPANY_CURRENCY (default "INR")

Idempotent: re-running ensures the company, chart of accounts, posting
profiles, fiscal periods, number sequences, warehouse and superadmin exist
without duplicating them. The superadmin is created with
must_change_password=True.
"""
import os
import sys
from datetime import date, timedelta

from app.core.config import settings
from app.core.db import Base, SessionLocal, engine
from app.domain.models import (
    Account, Company, FiscalPeriod, NumberSequence, PipelineStage, PostingProfile, Role,
    RolePermission, User, UserRole, Warehouse,
)
from app.security.rules import hash_password

ACCOUNTS = [
    ("1000", "Cash & Bank", "asset"), ("1100", "Accounts Receivable", "asset"),
    ("1200", "Inventory", "asset"), ("1500", "Fixed Assets", "asset"),
    ("1550", "Accumulated Depreciation", "asset"), ("2000", "Accounts Payable", "liability"),
    ("2100", "Taxes Payable", "liability"), ("3000", "Owner's Equity", "equity"),
    ("4000", "Sales Revenue", "revenue"), ("4100", "Sales Returns", "revenue"),
    ("5000", "Cost of Goods Sold", "expense"), ("6000", "Operating Expenses", "expense"),
    ("7000", "Depreciation", "expense"), ("8000", "Interest & Finance Costs", "expense"),
    ("8100", "FX Gain", "revenue"), ("8200", "FX Loss", "expense"), ("9000", "Bank Clearing", "asset"),
]

SEQUENCES = [
    ("ar_invoice", "INV"), ("ap_invoice", "PINV"), ("sales_quote", "SQ"), ("sales_order", "SO"),
    ("purchase_request", "PR"), ("rfq", "RFQ"), ("supplier_quote", "SUP"), ("purchase_order", "PO"),
    ("goods_receipt", "GRN"), ("stock_transfer", "ST"), ("receipt", "RCT"), ("payment", "PMT"),
    ("sales_delivery", "DN"), ("service_ticket", "TKT"),
]


def _add_months(d: date, months: int) -> date:
    m = d.month + months
    y = d.year + (m - 1) // 12
    m = ((m - 1) % 12) + 1
    return d.replace(year=y, month=m, day=1)


def main() -> int:
    username = os.getenv("PEAOPS_SUPERADMIN_USERNAME", "superadmin").strip().lower()
    password = os.getenv("PEAOPS_SUPERADMIN_PASSWORD", "")
    if not username or not password:
        print("bootstrap: PEAOPS_SUPERADMIN_USERNAME and PEAOPS_SUPERADMIN_PASSWORD are required", file=sys.stderr)
        return 2
    code = os.getenv("PEAOPS_FIRST_COMPANY_CODE", "ACME").strip().upper()
    name = os.getenv("PEAOPS_FIRST_COMPANY_NAME", "Acme Pvt Ltd").strip()
    currency = os.getenv("PEAOPS_FIRST_COMPANY_CURRENCY", "INR").strip().upper() or "INR"

    if settings.auto_create_schema:
        Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        company = db.query(Company).filter(Company.code == code).first()
        if not company:
            company = Company(code=code, name=name, base_currency=currency)
            db.add(company)
            db.flush()
            print(f"bootstrap: company created id={company.id} code={code}")
        else:
            print(f"bootstrap: company exists id={company.id} code={code}")

        account_ids = {}
        for acct_code, acct_name, acct_type in ACCOUNTS:
            existing = db.query(Account).filter(Account.company_id == company.id, Account.code == acct_code).first()
            if existing:
                account_ids[acct_code] = existing.id
            else:
                account = Account(company_id=company.id, code=acct_code, name=acct_name, account_type=acct_type)
                db.add(account)
                db.flush()
                account_ids[acct_code] = account.id

        if not db.query(PostingProfile).filter(PostingProfile.company_id == company.id, PostingProfile.profile_type == "sales").first():
            db.add(PostingProfile(
                company_id=company.id, profile_type="sales",
                receivable_account_id=account_ids["1100"], revenue_account_id=account_ids["4000"],
                sales_returns_account_id=account_ids["4100"], inventory_account_id=account_ids["1200"],
                cogs_account_id=account_ids["5000"], asset_account_id=account_ids["1500"],
                accumulated_depreciation_account_id=account_ids["1550"],
                depreciation_expense_account_id=account_ids["7000"], clearing_account_id=account_ids["9000"],
                fx_gain_account_id=account_ids["8100"], fx_loss_account_id=account_ids["8200"]))
        if not db.query(PostingProfile).filter(PostingProfile.company_id == company.id, PostingProfile.profile_type == "procurement").first():
            db.add(PostingProfile(
                company_id=company.id, profile_type="procurement",
                payable_account_id=account_ids["2000"], inventory_account_id=account_ids["1200"],
                expense_account_id=account_ids["6000"], clearing_account_id=account_ids["9000"],
                fx_gain_account_id=account_ids["8100"], fx_loss_account_id=account_ids["8200"]))

        today = date.today()
        for delta in (-1, 0, 1):
            first = _add_months(date(today.year, today.month, 1), delta)
            period_code = f"FY{first.strftime('%y-%m')}"
            if not db.query(FiscalPeriod).filter(FiscalPeriod.company_id == company.id, FiscalPeriod.code == period_code).first():
                nxt = _add_months(first, 1)
                db.add(FiscalPeriod(company_id=company.id, code=period_code, name=first.strftime("%b %Y"),
                                    start_date=first, end_date=nxt - timedelta(days=1),
                                    status="closed" if delta == -1 else "open"))

        for doc_type, prefix in SEQUENCES:
            if not db.query(NumberSequence).filter(NumberSequence.company_id == company.id, NumberSequence.document_type == doc_type).first():
                db.add(NumberSequence(company_id=company.id, document_type=doc_type, prefix=prefix, next_number=1, padding=5))

        if not db.query(Warehouse).filter(Warehouse.company_id == company.id, Warehouse.code == "MAIN").first():
            db.add(Warehouse(company_id=company.id, code="MAIN", name="Main warehouse"))

        if not db.query(PipelineStage).filter(PipelineStage.company_id == company.id).first():
            default_stages = [
                ("prospecting", "Prospecting", 10, False, False), ("qualified", "Qualified", 25, False, False),
                ("proposal", "Proposal", 50, False, False), ("negotiation", "Negotiation", 75, False, False),
                ("won", "Won", 100, True, False), ("lost", "Lost", 0, False, True),
            ]
            for idx, (s_code, s_name, s_prob, s_won, s_lost) in enumerate(default_stages, start=1):
                db.add(PipelineStage(company_id=company.id, code=s_code, name=s_name, sort_order=idx,
                                     default_probability=s_prob, is_won=s_won, is_lost=s_lost))

        role = db.query(Role).filter(Role.company_id == company.id, Role.code == "super_admin").first()
        if not role:
            role = Role(company_id=company.id, code="super_admin", name="Super Administrator", system_role=True)
            db.add(role)
            db.flush()
            db.add(RolePermission(role_id=role.id, permission="super_admin:*"))

        user = db.query(User).filter(User.company_id == company.id, User.username == username).first()
        if not user:
            user = User(company_id=company.id, username=username, display_name="Super Administrator",
                        password_hash=hash_password(password), must_change_password=True)
            db.add(user)
            db.flush()
            db.add(UserRole(user_id=user.id, role_id=role.id))
            print(f"bootstrap: superadmin '{username}' created (password change required on first login)")
        else:
            if not db.query(UserRole).filter(UserRole.user_id == user.id, UserRole.role_id == role.id).first():
                db.add(UserRole(user_id=user.id, role_id=role.id))
            print(f"bootstrap: superadmin '{username}' already exists")

        db.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
