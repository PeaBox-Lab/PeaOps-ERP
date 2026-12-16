"""Phase 3 GST continued: e-way bills and TDS/TCS withholding."""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import app.services.gst_client as gst_client
from app.core.config import settings
from app.core.db import SessionLocal
from app.domain.models import (
    Account,
    BankAccount,
    Company,
    EWayBillRecord,
    JournalEntry,
    Party,
    PostingProfile,
    Role,
    RolePermission,
    SalesDelivery,
    SalesOrder,
    TdsRate,
    User,
    UserRole,
    Warehouse,
)
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"
TODAY = date.today()


def _seed(prefix: str):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency="INR",
                          gstin="29ABCDE1234F1Z5", state_code="29", address="Bangalore 560001")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="admin:*"))
        user = User(company_id=company.id, username="admin", display_name="Admin",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        accounts = {}
        for code, name, kind in [("1000", "Cash & Bank", "asset"), ("1100", "Accounts Receivable", "asset"),
                                 ("1200", "Inventory", "asset"), ("2000", "Accounts Payable", "liability"),
                                 ("2100", "Tax Withheld Payable", "liability"), ("4000", "Sales Revenue", "revenue"),
                                 ("6000", "Operating Expenses", "expense"), ("9000", "Bank Clearing", "asset")]:
            account = Account(company_id=company.id, code=code, name=name, account_type=kind)
            db.add(account); db.flush(); accounts[code] = account.id
        db.add(PostingProfile(company_id=company.id, profile_type="sales",
                              receivable_account_id=accounts["1100"], revenue_account_id=accounts["4000"],
                              inventory_account_id=accounts["1200"], clearing_account_id=accounts["9000"],
                              tax_withheld_account_id=accounts["2100"]))
        db.add(PostingProfile(company_id=company.id, profile_type="procurement",
                              payable_account_id=accounts["2000"], inventory_account_id=accounts["1200"],
                              expense_account_id=accounts["6000"], clearing_account_id=accounts["9000"],
                              tax_withheld_account_id=accounts["2100"]))
        bank = BankAccount(company_id=company.id, code="BANK", name="Current Account",
                           gl_account_id=accounts["1000"])
        supplier = Party(company_id=company.id, party_type="supplier", code=f"SUP-{suffix}", name="Supplier Co")
        customer = Party(company_id=company.id, party_type="customer", code=f"CUS-{suffix}", name="Client Co",
                         gstin="29FGHIJ5678K1Z2")
        wh = Warehouse(company_id=company.id, code="MAIN", name="Main warehouse")
        db.add_all([bank, supplier, customer, wh]); db.flush()
        db.add(TdsRate(company_id=company.id, section="194C", rate_pct=Decimal("2"),
                       threshold_amount=Decimal("30000"), nature_of_payment="Contractor payments"))
        db.add(TdsRate(company_id=company.id, section="206C", rate_pct=Decimal("1"),
                       threshold_amount=Decimal("0"), nature_of_payment="TCS on sales"))
        db.commit()
        return company.id, {"bank": bank.id, "supplier": supplier.id, "customer": customer.id,
                            "wh": wh.id, "accounts": accounts, "user": user.id}


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _delivery(company_id, customer_id, wh_id, status="posted"):
    with SessionLocal() as db:
        order = SalesOrder(company_id=company_id, customer_id=customer_id, number=f"SO-{uuid.uuid4().hex[:6]}",
                           order_date=TODAY, promised_date=TODAY, currency="INR", status="delivered")
        db.add(order); db.flush()
        delivery = SalesDelivery(company_id=company_id, sales_order_id=order.id,
                                 number=f"DN-{uuid.uuid4().hex[:6]}", delivery_date=TODAY,
                                 warehouse_id=wh_id, status=status)
        db.add(delivery); db.commit()
        return delivery.id, order.id


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload, self.status_code = payload, status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        assert self.status_code < 400


@pytest.fixture
def fake_gst(monkeypatch):
    calls = []

    def fake_post(url, json=None, **_kwargs):
        calls.append({"url": url, "json": json})
        if "/eway/cancel" in url:
            return _FakeResponse({"ewbNo": json["ewbNo"], "cancelled": True})
        if "/eway" in url:
            return _FakeResponse({"ewbNo": "291234567890", "validUpto": "2026-12-15T23:59:00"})
        return _FakeResponse({"irn": "b" * 64, "ackNo": 1, "ackDt": "2026-12-12T10:00:00", "signedQrCode": "QR"})

    monkeypatch.setattr(settings, "gst_api_base_url", "https://nic.example.test")
    monkeypatch.setattr(settings, "gst_api_token", "nic-token")
    monkeypatch.setattr(gst_client.httpx, "post", fake_post)
    return calls


# ---- e-way bills ----
def test_eway_generate_idempotent_and_cancel(fake_gst):
    company_id, ids = _seed("EWAY")
    other_id, _ = _seed("EWAYO")
    headers, other_headers = _auth(company_id), _auth(other_id)
    delivery_id, _ = _delivery(company_id, ids["customer"], ids["wh"])

    body = {"distance_km": 120, "vehicle_no": "KA01AB1234", "transporter_id": "29AAECE1234A1Z5",
            "transporter_name": "RoadTrans", "from_pin": "560001", "to_pin": "110001"}
    generated = client.post(f"/api/v1/gst/sales-deliveries/{delivery_id}/ewaybill", json=body, headers=headers)
    assert generated.status_code == 200, generated.text
    data = generated.json()
    assert data["status"] == "generated"
    assert data["ewb_no"] == "291234567890"
    assert data["replayed"] is False

    fetched = client.get(f"/api/v1/gst/sales-deliveries/{delivery_id}/ewaybill", headers=headers)
    assert fetched.json()["ewb_no"] == "291234567890"
    assert client.get(f"/api/v1/gst/sales-deliveries/{delivery_id}/ewaybill", headers=other_headers).status_code == 403

    again = client.post(f"/api/v1/gst/sales-deliveries/{delivery_id}/ewaybill", json=body, headers=headers)
    assert again.json()["replayed"] is True
    eway_calls = [c for c in fake_gst if "/eway" in c["url"] and "cancel" not in c["url"]]
    assert len(eway_calls) == 1

    cancelled = client.post(f"/api/v1/gst/sales-deliveries/{delivery_id}/ewaybill/cancel",
                            json={"reason_code": 2, "remark": "Entered wrong vehicle"}, headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancelled_at"]


@pytest.mark.usefixtures("fake_gst")
def test_eway_guards(monkeypatch):
    company_id, ids = _seed("EWAYG")
    headers = _auth(company_id)
    voided_id, _ = _delivery(company_id, ids["customer"], ids["wh"], status="voided")
    body = {"distance_km": 50, "vehicle_no": "KA01AB9999"}
    assert client.post(f"/api/v1/gst/sales-deliveries/{voided_id}/ewaybill", json=body, headers=headers).status_code == 409

    monkeypatch.setattr(settings, "gst_api_base_url", "")
    delivery_id, _ = _delivery(company_id, ids["customer"], ids["wh"])
    blocked = client.post(f"/api/v1/gst/sales-deliveries/{delivery_id}/ewaybill", json=body, headers=headers)
    assert blocked.status_code == 409, blocked.text
    with SessionLocal() as db:
        record = db.query(EWayBillRecord).filter_by(company_id=company_id, delivery_id=delivery_id).one()
        assert record.status == "failed"


# ---- TDS / TCS ----
def _payment(company_id, ids, headers, payment_type, party_id, amount, section=None, reference=None):
    body = {
        "company_id": company_id, "party_id": party_id, "bank_account_id": ids["bank"],
        "payment_type": payment_type, "reference": reference or f"PAY-{uuid.uuid4().hex[:6]}",
        "payment_date": str(TODAY), "amount": amount,
    }
    if section: body["tds_section"] = section
    return client.post("/api/v1/payments", json=body, headers=headers)


def _journal_line_map(entry_id):
    with SessionLocal() as db:
        entry = db.get(JournalEntry, entry_id)
        return {line.account_id: (Decimal(line.debit), Decimal(line.credit)) for line in entry.lines}


def test_tds_withheld_on_supplier_payment_gl():
    company_id, ids = _seed("TDS")
    headers = _auth(company_id)
    accounts = ids["accounts"]

    paid = _payment(company_id, ids, headers, "payment", ids["supplier"], 100000, section="194C")
    assert paid.status_code == 200, paid.text
    data = paid.json()
    assert data["tds_amount"] == "2000.00"
    assert data["tds_section"] == "194C"
    assert data["journal_entry_id"]
    lines = _journal_line_map(data["journal_entry_id"])
    assert lines[accounts["2000"]][0] == Decimal("100000.00")   # Dr AP gross
    assert lines[accounts["1000"]][1] == Decimal("98000.00")   # Cr bank net
    assert lines[accounts["2100"]][1] == Decimal("2000.00")    # Cr TDS payable

    # Below threshold: no withholding, plain two-line journal.
    small = _payment(company_id, ids, headers, "payment", ids["supplier"], 10000, section="194C")
    assert small.json()["tds_amount"] == "0.00"
    lines = _journal_line_map(small.json()["journal_entry_id"])
    assert len(lines) == 2
    assert accounts["2100"] not in lines

    # Unconfigured section fails atomically.
    before = client.get(f"/api/v1/payments?company_id={company_id}", headers=headers).json()
    blocked = _payment(company_id, ids, headers, "payment", ids["supplier"], 50000, section="194J")
    assert blocked.status_code == 409, blocked.text
    after = client.get(f"/api/v1/payments?company_id={company_id}", headers=headers).json()
    assert len(after) == len(before)


def test_tcs_collected_on_receipt_gl():
    company_id, ids = _seed("TCS")
    headers = _auth(company_id)
    accounts = ids["accounts"]

    received = _payment(company_id, ids, headers, "receipt", ids["customer"], 20000, section="206C")
    assert received.status_code == 200, received.text
    data = received.json()
    assert data["tds_amount"] == "200.00"  # TCS collected, same field
    lines = _journal_line_map(data["journal_entry_id"])
    assert lines[accounts["1000"]][0] == Decimal("19800.00")   # Dr bank net
    assert lines[accounts["2100"]][0] == Decimal("200.00")     # Dr tax withheld (receivable)
    assert lines[accounts["1100"]][1] == Decimal("20000.00")   # Cr AR gross


def test_tds_challan_and_summary():
    company_id, ids = _seed("TDSSUM")
    other_id, _ = _seed("TDSSUMO")
    headers, other_headers = _auth(company_id), _auth(other_id)

    paid = _payment(company_id, ids, headers, "payment", ids["supplier"], 100000, section="194C").json()
    plain = _payment(company_id, ids, headers, "payment", ids["supplier"], 5000).json()

    assert client.patch(f"/api/v1/payments/{plain['id']}/tds-challan",
                        json={"challan_ref": "CH-1"}, headers=headers).status_code == 409
    marked = client.patch(f"/api/v1/payments/{paid['id']}/tds-challan",
                          json={"challan_ref": "CH-2026-001"}, headers=headers)
    assert marked.status_code == 200, marked.text
    assert marked.json()["challan_ref"] == "CH-2026-001"
    assert client.patch(f"/api/v1/payments/{paid['id']}/tds-challan",
                        json={"challan_ref": "X"}, headers=other_headers).status_code == 403

    summary = client.get(f"/api/v1/gst/tds-summary?company_id={company_id}&from_date={TODAY}&to_date={TODAY}", headers=headers)
    assert summary.status_code == 200, summary.text
    rows = summary.json()
    row = next(r for r in rows if r["section"] == "194C")
    assert row["kind"] == "TDS"
    assert row["payment_count"] == 1
    assert Decimal(row["gross_amount"]) == Decimal("100000.00")
    assert Decimal(row["tax_withheld"]) == Decimal("2000.00")
    assert row["with_challan"] == 1
