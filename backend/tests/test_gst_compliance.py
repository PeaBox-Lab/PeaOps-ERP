"""GST compliance: IRN registration persistence and GSTR exports."""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import app.services.gst_client as gst_client
from app.core.db import SessionLocal
from app.domain.models import (
    Company,
    EInvoiceRecord,
    Invoice,
    InvoiceLine,
    Party,
    Role,
    RolePermission,
    User,
    UserRole,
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
                          gstin="29ABCDE1234F1Z5", state_code="29")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="admin:*"))
        user = User(company_id=company.id, username="admin", display_name="Admin",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        buyer_b2b = Party(company_id=company.id, party_type="customer", code=f"B2B-{suffix}",
                          name="B2B Buyer", gstin="29FGHIJ5678K1Z2")
        buyer_b2c = Party(company_id=company.id, party_type="customer", code=f"B2C-{suffix}", name="Walk-in")
        db.add_all([buyer_b2b, buyer_b2c]); db.flush()
        db.commit()
        return company.id, {"b2b": buyer_b2b.id, "b2c": buyer_b2c.id}


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _invoice(company_id, party_id, number, amount=10000, tax_rate=18, status="open", invoice_type="ar"):
    with SessionLocal() as db:
        inv = Invoice(company_id=company_id, party_id=party_id, invoice_type=invoice_type, number=number,
                      invoice_date=TODAY, due_date=TODAY, currency="INR", status=status,
                      description="GST test invoice")
        inv.lines = [InvoiceLine(description="Consulting", quantity=1, unit_price=amount, tax_rate=tax_rate)]
        inv.recalculate()
        db.add(inv); db.commit()
        return inv.id


class _FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("error", request=None, response=self)


@pytest.fixture
def fake_nic(monkeypatch):
    from app.core.config import settings

    calls = []

    def fake_post(url, json=None, headers=None, **_kwargs):
        calls.append({"url": url, "json": json, "headers": headers})
        if url.endswith("/cancel"):
            return _FakeResponse({"irn": json["irn"], "cancelled": True})
        return _FakeResponse({
            "irn": "a" * 64, "ackNo": 1234567890, "ackDt": "2026-12-12T10:00:00",
            "signedQrCode": "QR-FAKE-CODE",
        })

    monkeypatch.setattr(settings, "gst_api_base_url", "https://nic.example.test")
    monkeypatch.setattr(settings, "gst_api_token", "nic-token")
    monkeypatch.setattr(gst_client.httpx, "post", fake_post)
    return calls


def test_register_irn_persists_and_is_idempotent(fake_nic):
    company_id, parties = _seed("GSTREG")
    headers = _auth(company_id)
    invoice_id = _invoice(company_id, parties["b2b"], "INV-GST-1")

    registered = client.post(f"/api/v1/gst/invoices/{invoice_id}/register", json={}, headers=headers)
    assert registered.status_code == 200, registered.text
    data = registered.json()
    assert data["status"] == "registered"
    assert data["irn"] == "a" * 64
    assert data["ack_no"] == "1234567890"
    assert data["signed_qr_code"] == "QR-FAKE-CODE"
    assert data["replayed"] is False
    assert len(fake_nic) == 1
    assert fake_nic[0]["headers"]["Authorization"] == "Bearer nic-token"

    fetched = client.get(f"/api/v1/gst/invoices/{invoice_id}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["irn"] == "a" * 64

    again = client.post(f"/api/v1/gst/invoices/{invoice_id}/register", json={}, headers=headers)
    assert again.status_code == 200, again.text
    assert again.json()["replayed"] is True
    assert len(fake_nic) == 1  # no second NIC call


@pytest.mark.usefixtures("fake_nic")
def test_register_irn_guards_and_unconfigured(monkeypatch):
    company_id, parties = _seed("GSTGUARD")
    headers = _auth(company_id)
    draft_id = _invoice(company_id, parties["b2b"], "INV-GST-DRAFT", status="draft")
    assert client.post(f"/api/v1/gst/invoices/{draft_id}/register", json={}, headers=headers).status_code == 409

    other_id, other_parties = _seed("GSTGUARD2")
    foreign_id = _invoice(other_id, other_parties["b2b"], "INV-FOREIGN")
    assert client.post(f"/api/v1/gst/invoices/{foreign_id}/register", json={}, headers=headers).status_code == 403

    # Without GST API configuration registration fails closed (409) and the
    # failure is persisted for operators to see.
    from app.core.config import settings
    monkeypatch.setattr(settings, "gst_api_base_url", "")
    invoice_id = _invoice(company_id, parties["b2b"], "INV-GST-2")
    blocked = client.post(f"/api/v1/gst/invoices/{invoice_id}/register", json={}, headers=headers)
    assert blocked.status_code == 409, blocked.text
    with SessionLocal() as db:
        record = db.query(EInvoiceRecord).filter_by(company_id=company_id, invoice_id=invoice_id).one()
        assert record.status == "failed"


@pytest.mark.usefixtures("fake_nic")
def test_cancel_irn_flow():
    company_id, parties = _seed("GSTCXL")
    headers = _auth(company_id)
    invoice_id = _invoice(company_id, parties["b2b"], "INV-GST-3")

    # Cannot cancel before registration.
    assert client.post(f"/api/v1/gst/invoices/{invoice_id}/cancel",
                       json={"reason_code": 1, "remark": "duplicate"}, headers=headers).status_code == 409

    client.post(f"/api/v1/gst/invoices/{invoice_id}/register", json={}, headers=headers)
    cancelled = client.post(f"/api/v1/gst/invoices/{invoice_id}/cancel",
                            json={"reason_code": 1, "remark": "duplicate"}, headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancelled_at"]

    fetched = client.get(f"/api/v1/gst/invoices/{invoice_id}", headers=headers).json()
    assert fetched["status"] == "cancelled"


def test_gstr1_and_gstr3b_exports():
    company_id, parties = _seed("GSTR")
    headers = _auth(company_id)
    _invoice(company_id, parties["b2b"], "INV-B2B-1", amount=10000)
    _invoice(company_id, parties["b2c"], "INV-B2C-1", amount=5000)
    _invoice(company_id, parties["b2b"], "INV-DRAFT", amount=99999, status="draft")

    gstr1 = client.get(
        f"/api/v1/gst/gstr1?company_id={company_id}&from_date={TODAY}&to_date={TODAY}", headers=headers)
    assert gstr1.status_code == 200, gstr1.text
    data = gstr1.json()
    assert len(data["b2b"]) == 1
    assert data["b2b"][0]["inv_no"] == "INV-B2B-1"
    assert data["b2b"][0]["buyer_gstin"] == "29FGHIJ5678K1Z2"
    assert len(data["b2cl"]) == 1
    assert data["b2cl"][0]["inv_no"] == "INV-B2C-1"
    assert data["totals"]["invoice_count"] == 2
    assert Decimal(data["totals"]["taxable_value"]) == Decimal("15000")
    assert Decimal(data["totals"]["tax"]) == Decimal("2700")
    # Same-state buyer (29) -> CGST/SGST split; walk-in B2C -> IGST.
    assert Decimal(data["b2b"][0]["cgst"]) == Decimal("900.00")
    assert data["hsn"]

    gstr3b = client.get(
        f"/api/v1/gst/gstr3b?company_id={company_id}&from_date={TODAY}&to_date={TODAY}", headers=headers)
    assert gstr3b.status_code == 200, gstr3b.text
    summary = gstr3b.json()
    assert Decimal(summary["taxable_value"]) == Decimal("15000")
    assert Decimal(summary["cgst"]) == Decimal("900.00")
    assert Decimal(summary["sgst"]) == Decimal("900.00")
    assert Decimal(summary["igst"]) == Decimal("900.00")
    assert summary["invoice_count"] == 2
