"""Phase 1 finance-core acceptance coverage."""
import uuid
from datetime import date

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import (
    Account,
    BankAccount,
    Company,
    FiscalPeriod,
    GoodsReceipt,
    GoodsReceiptLine,
    Item,
    JournalEntry,
    Party,
    PostingProfile,
    PurchaseOrder,
    PurchaseOrderLine,
    Role,
    RolePermission,
    User,
    UserRole,
)
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"


def _seed(prefix: str, permissions: tuple[str, ...] = ("admin:*",)):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency="INR")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
        db.add(role); db.flush()
        for permission in permissions:
            db.add(RolePermission(role_id=role.id, permission=permission))
        user = User(company_id=company.id, username="admin", display_name="Admin",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))

        account_ids = {}
        for code, name, kind in [
            ("1000", "Cash & Bank", "bank"), ("1100", "Accounts Receivable", "asset"),
            ("1200", "Inventory", "asset"), ("1500", "Fixed Assets", "asset"),
            ("1550", "Accumulated Depreciation", "asset"), ("2000", "Accounts Payable", "liability"),
            ("4000", "Sales Revenue", " revenue".strip()), ("4100", "Sales Returns", "revenue"),
            ("7000", "Depreciation", "expense"), ("8100", "FX Gain", "revenue"),
            ("8200", "FX Loss", "expense"), ("9000", "Bank Clearing", "asset"),
        ]:
            account = Account(company_id=company.id, code=code, name=name, account_type=kind)
            db.add(account); db.flush(); account_ids[code] = account.id

        profile = PostingProfile(company_id=company.id, profile_type="sales",
                                 receivable_account_id=account_ids["1100"], revenue_account_id=account_ids["4000"],
                                 sales_returns_account_id=account_ids["4100"], inventory_account_id=account_ids["1200"],
                                 asset_account_id=account_ids["1500"],
                                 accumulated_depreciation_account_id=account_ids["1550"],
                                 depreciation_expense_account_id=account_ids["7000"],
                                 clearing_account_id=account_ids["9000"], fx_gain_account_id=account_ids["8100"],
                                 fx_loss_account_id=account_ids["8200"])
        db.add(profile)
        db.add(PostingProfile(company_id=company.id, profile_type="procurement",
                              payable_account_id=account_ids["2000"], inventory_account_id=account_ids["1200"],
                              expense_account_id=account_ids["9000"], clearing_account_id=account_ids["9000"]))
        bank = BankAccount(company_id=company.id, code="BANK", name="Current Account",
                           gl_account_id=account_ids["1000"])
        db.add(bank); db.flush()
        db.commit()
        return company.id, account_ids, bank.id, suffix


def _auth(company_id: int):
    response = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin",
                                                        "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _customer(company_id: int, headers: dict, suffix: str):
    r = client.post("/api/v1/parties", json={"company_id": company_id, "party_type": "customer",
                                             "code": f"CUST-{suffix}", "name": "Test Customer"}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _invoice(company_id: int, headers: dict, party_id: int, suffix: str, *, amount: int = 1000,
             currency: str = "INR", exchange_rate: float = 1):
    r = client.post("/api/v1/invoices", json={
        "company_id": company_id, "party_id": party_id, "invoice_type": "ar",
        "number": f"INV-{suffix}-{uuid.uuid4().hex[:5]}", "invoice_date": str(date.today()),
        "due_date": str(date.today()), "currency": currency, "exchange_rate": exchange_rate,
        "lines": [{"description": "Services", "quantity": 1, "unit_price": amount, "tax_rate": 0}],
    }, headers=headers)
    assert r.status_code == 200, r.text
    posted = client.post(f"/api/v1/invoices/{r.json()['id']}/post", json={}, headers=headers)
    assert posted.status_code == 200, posted.text
    return r.json()["id"]


def _sync(company_id: int, headers: dict, **kwargs):
    r = client.post("/api/v1/finance/subledger/sync", json={"company_id": company_id, **kwargs}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_subledger_sync_is_idempotent_and_reversals_respect_closed_periods():
    company_id, _accounts, _, suffix = _seed("FIN")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)
    invoice_id = _invoice(company_id, headers, party_id, suffix)

    first = _sync(company_id, headers)
    # Phase 2B: invoice GL posts atomically at invoice-post time, so sync
    # finds it already linked and does not post it again.
    assert not any(item["source"] == "invoice" and item["id"] == invoice_id for item in first["posted"])
    second = _sync(company_id, headers)
    assert second["posted_count"] == 0

    balances = {row["code"]: row for row in client.get(f"/api/v1/trial-balance?company_id={company_id}",
                                                       headers=headers).json()}
    assert float(balances["1100"]["debit"]) >= 1000
    assert float(balances["4000"]["credit"]) >= 1000

    reversal = client.post(f"/api/v1/finance/invoices/{invoice_id}/reverse",
                           json={"reversal_date": str(date.today())}, headers=headers)
    assert reversal.status_code == 200, reversal.text
    after = {row["code"]: row for row in client.get(f"/api/v1/trial-balance?company_id={company_id}",
                                                    headers=headers).json()}
    assert float(after["1100"]["balance"]) == 0
    assert float(after["4000"]["balance"]) == 0

    invoice2 = _invoice(company_id, headers, party_id, suffix)
    _sync(company_id, headers)
    with SessionLocal() as db:
        db.add(FiscalPeriod(company_id=company_id, code=f"CLOSED-{suffix}", name="Closed",
                            start_date=date.today(), end_date=date.today(), status="closed"))
        db.commit()
    blocked = client.post(f"/api/v1/finance/invoices/{invoice2}/reverse",
                          json={"reversal_date": str(date.today())}, headers=headers)
    assert blocked.status_code == 409, blocked.text


def test_budget_variance_and_cash_flow_reflect_posted_entries():
    company_id, accounts, bank_id, suffix = _seed("BUD")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)
    _invoice(company_id, headers, party_id, suffix, amount=2000)
    _sync(company_id, headers)

    budget = client.post("/api/v1/finance/budgets", json={
        "company_id": company_id, "name": "Revenue target", "account_id": accounts["4000"],
        "period_start": str(date.today()), "period_end": str(date.today()), "amount": 1000,
        "alert_threshold": 80,
    }, headers=headers)
    assert budget.status_code == 200, budget.text
    variance = client.get(f"/api/v1/finance/budgets/variance?company_id={company_id}", headers=headers).json()
    assert variance[0]["actual"] == "2000.00"
    assert variance[0]["variance"] == "-1000.00"
    assert variance[0]["alert"] is True

    payment = client.post("/api/v1/payments", json={
        "company_id": company_id, "party_id": party_id, "bank_account_id": bank_id,
        "payment_type": "receipt", "reference": f"RCT-{suffix}", "payment_date": str(date.today()),
        "amount": 2000,
    }, headers=headers)
    assert payment.status_code == 200, payment.text
    _sync(company_id, headers)
    cash = client.get(f"/api/v1/finance/cash-flow?company_id={company_id}", headers=headers)
    assert cash.status_code == 200, cash.text
    assert float(cash.json()["cash_inflow"]) >= 2000
    assert float(cash.json()["net_cash_movement"]) >= 2000


def test_bank_reconciliation_matches_and_posts_unmatched_lines():
    company_id, _accounts, bank_id, suffix = _seed("BNK")
    headers = _auth(company_id)
    recon = client.post(f"/api/v1/bank-reconciliations?company_id={company_id}&bank_account_id={bank_id}"
                        f"&statement_date={date.today()}&opening_balance=0&closing_balance=1500", json={}, headers=headers)
    assert recon.status_code == 200, recon.text
    recon_id = recon.json()["id"]

    line = client.post("/api/v1/finance/bank-statement-lines", json={
        "company_id": company_id, "bank_account_id": bank_id, "reconciliation_id": recon_id,
        "statement_date": str(date.today()), "description": "Customer receipt", "reference": "RCT-BANK",
        "amount": 1000, "direction": "credit", "currency": "INR",
    }, headers=headers)
    assert line.status_code == 200, line.text

    party_id = _customer(company_id, headers, suffix)
    payment = client.post("/api/v1/payments", json={
        "company_id": company_id, "party_id": party_id, "bank_account_id": bank_id,
        "payment_type": "receipt", "reference": "RCT-BANK", "payment_date": str(date.today()),
        "amount": 1000,
    }, headers=headers)
    assert payment.status_code == 200, payment.text
    _sync(company_id, headers, include_invoices=False, include_grns=False)

    match = client.post(f"/api/v1/finance/bank-reconciliations/{recon_id}/auto-match",
                        json={"tolerance_days": 3, "auto_post_unmatched": False}, headers=headers)
    assert match.status_code == 200, match.text
    assert match.json()["matched"] == 1
    assert match.json()["matched_count"] == 1

    client.post("/api/v1/finance/bank-statement-lines", json={
        "company_id": company_id, "bank_account_id": bank_id, "reconciliation_id": recon_id,
        "statement_date": str(date.today()), "description": "Bank fee", "reference": "FEE",
        "amount": 500, "direction": "debit", "currency": "INR",
    }, headers=headers)
    auto = client.post(f"/api/v1/finance/bank-reconciliations/{recon_id}/auto-match",
                       json={"tolerance_days": 3, "auto_post_unmatched": True}, headers=headers)
    assert auto.status_code == 200, auto.text
    assert auto.json()["auto_posted"] == 1
    lines = client.get(f"/api/v1/finance/bank-statement-lines?company_id={company_id}&reconciliation_id={recon_id}",
                       headers=headers).json()
    assert any(item["description"] == "Bank fee" and item["status"] == "clearing" for item in lines)


def test_multi_currency_revaluation_posts_once():
    company_id, _accounts, _, suffix = _seed("FXR")
    headers = _auth(company_id)
    client.post("/api/v1/finance/currencies", json={"company_id": company_id, "code": "USD",
                                                    "name": "US Dollar", "symbol": "$"}, headers=headers)
    rate = client.post("/api/v1/finance/exchange-rates", json={
        "company_id": company_id, "from_currency": "USD", "to_currency": "INR",
        "rate": 80, "effective_date": str(date.today()), "source": "test",
    }, headers=headers)
    assert rate.status_code == 200, rate.text

    party_id = _customer(company_id, headers, suffix)
    invoice_id = _invoice(company_id, headers, party_id, suffix, currency="USD", exchange_rate=75)
    _sync(company_id, headers)
    revalue = client.post("/api/v1/finance/fx-revalue", json={
        "company_id": company_id, "as_of": str(date.today()),
    }, headers=headers)
    assert revalue.status_code == 200, revalue.text
    assert any(item["invoice_id"] == invoice_id and item["adjustment"] == "5000.00" for item in revalue.json()["posted"])

    again = client.post("/api/v1/finance/fx-revalue", json={
        "company_id": company_id, "as_of": str(date.today()),
    }, headers=headers)
    assert again.json()["posted"] == []


def test_fixed_asset_capitalize_depreciate_and_dispose():
    company_id, accounts, _, suffix = _seed("AST")
    headers = _auth(company_id)
    created = client.post(f"/api/v1/fixed-assets?company_id={company_id}&code=FA-{suffix}"
                          f"&name=Machine&purchase_date={date.today()}&cost=12000"
                          f"&useful_life_months=12&salvage_value=0", json={}, headers=headers)
    assert created.status_code == 200, created.text
    asset_id = created.json()["id"]

    linked = client.patch(f"/api/v1/finance/fixed-assets/{asset_id}", json={
        "asset_account_id": accounts["1500"],
        "accumulated_depreciation_account_id": accounts["1550"],
        "depreciation_expense_account_id": accounts["7000"],
    }, headers=headers)
    assert linked.status_code == 200, linked.text

    capitalize = client.post(f"/api/v1/finance/fixed-assets/{asset_id}/capitalize", json={}, headers=headers)
    assert capitalize.status_code == 200, capitalize.text
    depreciation = client.post(f"/api/v1/finance/fixed-assets/{asset_id}/depreciate",
                               json={"months": 1, "depreciation_date": str(date.today())}, headers=headers)
    assert depreciation.status_code == 200, depreciation.text
    assert depreciation.json()["amount"] == "1000.00"

    disposal = client.post(f"/api/v1/finance/fixed-assets/{asset_id}/dispose", json={
        "disposal_date": str(date.today()), "proceeds": 11000,
    }, headers=headers)
    assert disposal.status_code == 200, disposal.text
    assert disposal.json()["gain_loss"] == "0.00"


def test_credit_note_post_and_reverse():
    company_id, _accounts, _, suffix = _seed("CND")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)
    invoice_id = _invoice(company_id, headers, party_id, suffix)
    _sync(company_id, headers)

    note = client.post("/api/v1/finance/credit-debit-notes", json={
        "company_id": company_id, "source_invoice_id": invoice_id, "note_type": "credit",
        "number": f"CN-{suffix}", "note_date": str(date.today()), "amount": 250,
        "reason": "Price adjustment",
    }, headers=headers)
    assert note.status_code == 200, note.text
    note_id = note.json()["id"]

    posted = client.post(f"/api/v1/finance/credit-debit-notes/{note_id}/post", json={}, headers=headers)
    assert posted.status_code == 200, posted.text
    assert posted.json()["status"] == "posted"
    reversal_response = client.post(f"/api/v1/finance/credit-debit-notes/{note_id}/reverse",
                           json={"reversal_date": str(date.today())}, headers=headers)
    assert reversal_response.status_code == 200, reversal_response.text
    assert reversal_response.json()["status"] == "reversed"


def test_finance_endpoints_are_tenant_scoped():
    company_a, accounts_a, _, _suffix = _seed("FCA")
    company_b, _, _, _ = _seed("FCB")
    header_b = _auth(company_b)

    assert client.get(f"/api/v1/finance/budgets?company_id={company_a}", headers=header_b).status_code == 403
    assert client.post("/api/v1/finance/budgets", json={
        "company_id": company_a, "name": "Intrusion", "account_id": accounts_a["4000"],
        "period_start": str(date.today()), "period_end": str(date.today()), "amount": 1,
    }, headers=header_b).status_code == 403
    assert client.post("/api/v1/finance/subledger/sync", json={"company_id": company_a},
                       headers=header_b).status_code == 403


def test_foreign_currency_documents_post_base_amounts():
    company_id, _accounts, bank_id, suffix = _seed("FXB")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)
    invoice_id = _invoice(company_id, headers, party_id, suffix, amount=1000,
                          currency="USD", exchange_rate=75)

    invoices = client.get(f"/api/v1/invoices?company_id={company_id}", headers=headers).json()
    invoice = next(row for row in invoices if row["id"] == invoice_id)
    assert float(invoice["exchange_rate"]) == 75
    assert invoice["base_amount"] == "75000.00"

    _sync(company_id, headers, include_payments=False, include_grns=False)
    balances = {row["code"]: row for row in client.get(
        f"/api/v1/trial-balance?company_id={company_id}", headers=headers).json()}
    assert float(balances["1100"]["debit"]) == 75000
    assert float(balances["4000"]["credit"]) == 75000

    payment = client.post("/api/v1/payments", json={
        "company_id": company_id, "party_id": party_id, "bank_account_id": bank_id,
        "payment_type": "receipt", "reference": f"USD-RCT-{suffix}",
        "payment_date": str(date.today()), "amount": 100, "exchange_rate": 75,
    }, headers=headers)
    assert payment.status_code == 200, payment.text
    assert payment.json()["base_amount"] == "7500.00"
    _sync(company_id, headers, include_invoices=False, include_grns=False)
    balances = {row["code"]: row for row in client.get(
        f"/api/v1/trial-balance?company_id={company_id}", headers=headers).json()}
    assert float(balances["1000"]["debit"]) == 7500


def test_reversals_cancel_in_reports_and_budget_variance():
    company_id, accounts, _, suffix = _seed("REV")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)
    invoice_id = _invoice(company_id, headers, party_id, suffix, amount=2000)
    budget = client.post("/api/v1/finance/budgets", json={
        "company_id": company_id, "name": "Revenue target", "account_id": accounts["4000"],
        "period_start": str(date.today()), "period_end": str(date.today()), "amount": 1000,
    }, headers=headers)
    assert budget.status_code == 200, budget.text
    _sync(company_id, headers)

    variance = client.get(f"/api/v1/finance/budgets/variance?company_id={company_id}",
                          headers=headers).json()
    assert variance[0]["actual"] == "2000.00"

    reversal = client.post(f"/api/v1/finance/invoices/{invoice_id}/reverse",
                           json={"reversal_date": str(date.today())}, headers=headers)
    assert reversal.status_code == 200, reversal.text

    variance = client.get(f"/api/v1/finance/budgets/variance?company_id={company_id}",
                          headers=headers).json()
    assert variance[0]["actual"] == "0.00"
    income = client.get(f"/api/v1/reports/income-statement?company_id={company_id}",
                        headers=headers).json()
    assert income["revenue"] == "0.00"
    assert income["net_income"] == "0.00"
    balance = client.get(f"/api/v1/reports/balance-sheet?company_id={company_id}",
                         headers=headers).json()
    assert balance["balanced"] is True


def test_grn_sync_uses_received_quantity():
    company_id, _accounts, _, suffix = _seed("GRN")
    headers = _auth(company_id)
    with SessionLocal() as db:
        supplier = Party(company_id=company_id, party_type="supplier",
                         code=f"SUP-{suffix}", name="Test Supplier")
        item = Item(company_id=company_id, sku=f"SKU-{suffix}", name="Widget")
        db.add_all([supplier, item]); db.flush()
        order = PurchaseOrder(company_id=company_id, supplier_id=supplier.id,
                              number=f"PO-{suffix}", order_date=date.today(),
                              promised_date=date.today(), status="confirmed")
        db.add(order); db.flush()
        line = PurchaseOrderLine(order_id=order.id, item_id=item.id, description="Widget",
                                 quantity=10, unit_price=100)
        db.add(line); db.flush()
        receipt = GoodsReceipt(company_id=company_id, purchase_order_id=order.id,
                               number=f"GRN-{suffix}", receipt_date=date.today(), status="posted")
        db.add(receipt); db.flush()
        db.add(GoodsReceiptLine(receipt_id=receipt.id, purchase_order_line_id=line.id,
                                item_id=item.id, quantity=3))
        db.commit()

    result = _sync(company_id, headers, include_invoices=False, include_payments=False)
    assert any(item["source"] == "goods_receipt" and item["amount"] == "300.00"
               for item in result["posted"])
    balances = {row["code"]: row for row in client.get(
        f"/api/v1/trial-balance?company_id={company_id}", headers=headers).json()}
    assert float(balances["1200"]["debit"]) == 300
    assert float(balances["2000"]["credit"]) == 300


def test_disposal_accounts_for_impairment():
    company_id, accounts, _, suffix = _seed("IMP")
    headers = _auth(company_id)
    created = client.post(f"/api/v1/fixed-assets?company_id={company_id}&code=FA-{suffix}"
                          f"&name=Machine&purchase_date={date.today()}&cost=12000"
                          f"&useful_life_months=12&salvage_value=0", json={}, headers=headers)
    assert created.status_code == 200, created.text
    asset_id = created.json()["id"]
    linked = client.patch(f"/api/v1/finance/fixed-assets/{asset_id}", json={
        "asset_account_id": accounts["1500"],
        "accumulated_depreciation_account_id": accounts["1550"],
        "depreciation_expense_account_id": accounts["7000"],
        "impairment_loss": 2000,
    }, headers=headers)
    assert linked.status_code == 200, linked.text
    assert client.post(f"/api/v1/finance/fixed-assets/{asset_id}/capitalize",
                       json={}, headers=headers).status_code == 200
    depreciation = client.post(f"/api/v1/finance/fixed-assets/{asset_id}/depreciate",
                               json={"months": 1, "depreciation_date": str(date.today())},
                               headers=headers)
    assert depreciation.status_code == 200, depreciation.text
    disposal = client.post(f"/api/v1/finance/fixed-assets/{asset_id}/dispose", json={
        "disposal_date": str(date.today()), "proceeds": 10000,
    }, headers=headers)
    assert disposal.status_code == 200, disposal.text
    assert disposal.json()["gain_loss"] == "833.33"


def test_finance_post_permission_is_enforced():
    _, _, _, _ = _seed("CTRL", ("data:view", "finance:post"))
    controller_id, accounts, _, _suffix = _seed("CTRL2", ("data:view", "finance:post"))
    controller_headers = _auth(controller_id)
    created = client.post("/api/v1/finance/budgets", json={
        "company_id": controller_id, "name": "Controller budget",
        "account_id": accounts["4000"], "period_start": str(date.today()),
        "period_end": str(date.today()), "amount": 100,
    }, headers=controller_headers)
    assert created.status_code == 200, created.text

    readonly_id, _, _, _ = _seed("RO", ("data:view",))
    readonly_headers = _auth(readonly_id)
    assert client.get(f"/api/v1/finance/budgets?company_id={readonly_id}",
                      headers=readonly_headers).status_code == 200
    assert client.post("/api/v1/finance/budgets", json={
        "company_id": readonly_id, "name": "Denied", "account_id": accounts["4000"],
        "period_start": str(date.today()), "period_end": str(date.today()), "amount": 1,
    }, headers=readonly_headers).status_code == 403
    assert client.patch("/api/v1/finance/fixed-assets/999999", json={},
                        headers=readonly_headers).status_code == 403
    assert client.post("/api/v1/finance/subledger/sync", json={"company_id": readonly_id},
                       headers=readonly_headers).status_code == 403


def test_finance_path_id_endpoints_are_tenant_scoped():
    company_a, _accounts_a, bank_a, suffix = _seed("TNA")
    company_b, _, _, _ = _seed("TNB")
    headers_a, headers_b = _auth(company_a), _auth(company_b)
    party_id = _customer(company_a, headers_a, suffix)
    invoice_id = _invoice(company_a, headers_a, party_id, suffix)
    # Invoice GL posts atomically at post time now; fetch its journal directly.
    with SessionLocal() as db:
        journal_id = db.query(JournalEntry).filter_by(
            company_id=company_a, source_type="invoice", source_id=str(invoice_id)).one().id

    note = client.post("/api/v1/finance/credit-debit-notes", json={
        "company_id": company_a, "note_type": "credit", "number": f"TN-{suffix}",
        "note_date": str(date.today()), "amount": 100,
    }, headers=headers_a)
    assert note.status_code == 200, note.text

    asset = client.post(f"/api/v1/fixed-assets?company_id={company_a}&code=TA-{suffix}"
                        f"&name=Machine&purchase_date={date.today()}&cost=1000"
                        f"&useful_life_months=10&salvage_value=0", json={}, headers=headers_a)
    assert asset.status_code == 200, asset.text

    recon = client.post(f"/api/v1/bank-reconciliations?company_id={company_a}"
                        f"&bank_account_id={bank_a}&statement_date={date.today()}"
                        f"&opening_balance=0&closing_balance=0", json={}, headers=headers_a)
    assert recon.status_code == 200, recon.text

    assert client.post(f"/api/v1/finance/bank-reconciliations/{recon.json()['id']}/auto-match",
                       json={}, headers=headers_b).status_code == 403
    assert client.get(f"/api/v1/finance/bank-reconciliations/{recon.json()['id']}/summary",
                      headers=headers_b).status_code == 403
    assert client.post(f"/api/v1/finance/credit-debit-notes/{note.json()['id']}/post",
                       json={}, headers=headers_b).status_code == 403
    assert client.post(f"/api/v1/finance/journals/{journal_id}/reverse",
                       json={"reversal_date": str(date.today())}, headers=headers_b).status_code == 403
    assert client.post(f"/api/v1/finance/invoices/{invoice_id}/reverse",
                       json={"reversal_date": str(date.today())}, headers=headers_b).status_code == 403
    assert client.post(f"/api/v1/finance/fixed-assets/{asset.json()['id']}/capitalize",
                       json={}, headers=headers_b).status_code == 403


def test_invoice_post_without_profile_is_atomic():
    """Phase 2B: posting an invoice must post its GL journal in the same
    transaction. Without a posting profile the post fails 409, the invoice
    stays draft, and no half-posted journal remains."""
    from app.domain.models import Invoice

    company_id, accounts, _bank_id, suffix = _seed("ATOMICINV")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)
    with SessionLocal() as db:
        db.query(PostingProfile).filter_by(company_id=company_id).delete(); db.commit()

    created = client.post("/api/v1/invoices", json={
        "company_id": company_id, "party_id": party_id, "invoice_type": "ar",
        "number": f"INV-{suffix}-ATOMIC", "invoice_date": str(date.today()),
        "due_date": str(date.today()), "currency": "INR", "exchange_rate": 1,
        "lines": [{"description": "Services", "quantity": 1, "unit_price": 1000, "tax_rate": 0}],
    }, headers=headers)
    assert created.status_code == 200, created.text
    invoice_id = created.json()["id"]

    blocked = client.post(f"/api/v1/invoices/{invoice_id}/post", json={}, headers=headers)
    assert blocked.status_code == 409, blocked.text
    drafts = client.get(f"/api/v1/invoices?company_id={company_id}&status=draft", headers=headers).json()
    assert any(i["id"] == invoice_id for i in drafts)
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter_by(
            company_id=company_id, source_type="invoice", source_id=str(invoice_id)).count() == 0

    with SessionLocal() as db:
        db.add(PostingProfile(company_id=company_id, profile_type="sales",
                              receivable_account_id=accounts["1100"], revenue_account_id=accounts["4000"]))
        db.add(PostingProfile(company_id=company_id, profile_type="procurement",
                              payable_account_id=accounts["2000"], clearing_account_id=accounts["9000"]))
        db.commit()
    posted = client.post(f"/api/v1/invoices/{invoice_id}/post", json={}, headers=headers)
    assert posted.status_code == 200, posted.text
    assert posted.json()["journal_entry_id"]
    with SessionLocal() as db:
        assert db.query(JournalEntry).filter_by(
            company_id=company_id, source_type="invoice", source_id=str(invoice_id)).count() == 1
        assert db.get(Invoice, invoice_id).status == "open"
    sync = _sync(company_id, headers)
    assert not any(item["source"] == "invoice" and item["id"] == invoice_id for item in sync["posted"])


def test_payment_create_posts_gl_atomically():
    company_id, _accounts, bank_id, suffix = _seed("ATOMICPAY")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)

    payment = client.post("/api/v1/payments", json={
        "company_id": company_id, "party_id": party_id, "bank_account_id": bank_id,
        "payment_type": "receipt", "reference": f"RCT-{suffix}", "payment_date": str(date.today()),
        "amount": 700,
    }, headers=headers)
    assert payment.status_code == 200, payment.text
    assert payment.json()["journal_entry_id"]

    with SessionLocal() as db:
        entry = db.query(JournalEntry).filter_by(
            company_id=company_id, source_type="payment", source_id=str(payment.json()["id"])).one()
        assert entry.status == "posted"
    balances = {row["code"]: row for row in client.get(f"/api/v1/trial-balance?company_id={company_id}",
                                                       headers=headers).json()}
    assert float(balances["1000"]["debit"]) >= 700
    sync = _sync(company_id, headers)
    assert not any(item["source"] == "payment" for item in sync["posted"])


def test_integrated_sales_invoice_requires_complete_profile():
    """Phase 2B: integrated invoicing must not complete silently with
    journal_id=None when the sales posting profile is incomplete — it
    fails 409, persists nothing, and the same idempotency key can retry."""
    from app.domain.models import Invoice, NumberSequence, SalesOrder, SalesOrderLine

    company_id, accounts, _bank_id, suffix = _seed("INTSALES")
    headers = _auth(company_id)
    party_id = _customer(company_id, headers, suffix)
    with SessionLocal() as db:
        db.query(PostingProfile).filter_by(company_id=company_id).delete()
        db.add(NumberSequence(company_id=company_id, document_type="ar_invoice", prefix="INV", next_number=1, padding=5))
        item = Item(company_id=company_id, sku=f"SKU-{suffix}", name="Widget", unit="EA"); db.add(item); db.flush()
        cogs = Account(company_id=company_id, code="5000", name="Cost of Goods Sold", account_type="expense"); db.add(cogs); db.flush()
        order = SalesOrder(company_id=company_id, customer_id=party_id, number=f"SO-{suffix}",
                           order_date=date.today(), promised_date=date.today(), currency="INR", status="delivered")
        order.lines = [SalesOrderLine(item_id=item.id, description="Widget", quantity=2, unit_price=500, discount_percent=0, tax_rate=0)]
        order.recalculate(); db.add(order); db.commit()
        order_id = order.id
        cogs_id = cogs.id

    payload = {"idempotency_key": "sales-int-atomic-1", "invoice_date": str(date.today()), "due_date": str(date.today())}
    blocked = client.post(f"/api/v1/sales-orders/{order_id}/integrated-invoice", json=payload, headers=headers)
    assert blocked.status_code == 409, blocked.text
    assert "posting profile" in blocked.text
    with SessionLocal() as db:
        assert db.query(Invoice).filter_by(company_id=company_id).count() == 0
        assert db.get(SalesOrder, order_id).status == "delivered"

    with SessionLocal() as db:
        db.add(PostingProfile(company_id=company_id, profile_type="sales",
                              receivable_account_id=accounts["1100"], revenue_account_id=accounts["4000"],
                              inventory_account_id=accounts["1200"], cogs_account_id=cogs_id))
        db.commit()
    done = client.post(f"/api/v1/sales-orders/{order_id}/integrated-invoice", json=payload, headers=headers)
    assert done.status_code == 200, done.text
    assert done.json()["journal_id"]
    with SessionLocal() as db:
        assert db.get(SalesOrder, order_id).status == "invoiced"


def test_integrated_supplier_invoice_requires_profile_when_matched():
    company_id, accounts, _bank_id, suffix = _seed("INTSUPP")
    headers = _auth(company_id)
    with SessionLocal() as db:
        db.query(PostingProfile).filter_by(company_id=company_id).delete()
        from app.domain.models import NumberSequence
        db.add(NumberSequence(company_id=company_id, document_type="ap_invoice", prefix="PINV", next_number=1, padding=5))
        supplier = Party(company_id=company_id, party_type="supplier", code=f"SUP-{suffix}", name="Supplier Co")
        db.add(supplier); db.flush()
        item = Item(company_id=company_id, sku=f"SKU-{suffix}", name="Widget", unit="EA"); db.add(item); db.flush()
        order = PurchaseOrder(company_id=company_id, supplier_id=supplier.id, number=f"PO-{suffix}",
                              order_date=date.today(), promised_date=date.today(), currency="INR", status="received")
        line = PurchaseOrderLine(item_id=item.id, description="Widget", quantity=5, received_quantity=5, unit_price=200, discount_percent=0, tax_rate=0)
        order.lines = [line]; order.recalculate(); db.add(order); db.commit()
        order_id, line_id = order.id, line.id

    from app.domain.models import Invoice
    payload = {"idempotency_key": "supplier-int-atomic1", "invoice_date": str(date.today()),
               "due_date": str(date.today()),
               "lines": [{"purchase_order_line_id": line_id, "invoiced_quantity": 5, "unit_price": 200, "tax_rate": 0}]}
    blocked = client.post(f"/api/v1/purchase-orders/{order_id}/integrated-supplier-invoice", json=payload, headers=headers)
    assert blocked.status_code == 409, blocked.text
    assert "posting profile" in blocked.text
    with SessionLocal() as db:
        assert db.query(Invoice).filter_by(company_id=company_id).count() == 0

    with SessionLocal() as db:
        db.add(PostingProfile(company_id=company_id, profile_type="procurement",
                              payable_account_id=accounts["2000"], inventory_account_id=accounts["1200"]))
        db.commit()
    done = client.post(f"/api/v1/purchase-orders/{order_id}/integrated-supplier-invoice", json=payload, headers=headers)
    assert done.status_code == 200, done.text
    assert done.json()["journal_id"]
    assert done.json()["match_status"] == "matched"
