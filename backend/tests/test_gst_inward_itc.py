"""GSTR inward register + ITC summary (derived from posted AP invoices)."""
import uuid
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import Company, Invoice, InvoiceLine, Party, Role, RolePermission, User, UserRole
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
        sup_intra = Party(company_id=company.id, party_type="supplier", code=f"SI-{suffix}",
                          name="Intra Supplier", gstin="29FGHIJ5678K1Z2")
        sup_inter = Party(company_id=company.id, party_type="supplier", code=f"SE-{suffix}",
                          name="Inter Supplier", gstin="27FGHIJ5678K1Z2")
        buyer = Party(company_id=company.id, party_type="customer", code=f"BUY-{suffix}",
                      name="Buyer", gstin="29ZZZZZ9999Z1Z2")
        db.add_all([sup_intra, sup_inter, buyer]); db.flush()
        db.commit()
        return company.id, {"intra": sup_intra.id, "inter": sup_inter.id, "buyer": buyer.id}


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _invoice(company_id, party_id, number, amount=10000, tax_rate=18, status="open", invoice_type="ap"):
    with SessionLocal() as db:
        inv = Invoice(company_id=company_id, party_id=party_id, invoice_type=invoice_type, number=number,
                      invoice_date=TODAY, due_date=TODAY, currency="INR", status=status,
                      description="ITC test invoice")
        inv.lines = [InvoiceLine(description="Goods", quantity=1, unit_price=amount, tax_rate=tax_rate)]
        inv.recalculate()
        db.add(inv); db.commit()
        return inv.id


def _seeded():
    company_id, parties = _seed("ITC")
    # Intra-state ₹10,000 @18% -> CGST 900 / SGST 900. Inter-state ₹5,000 @18% -> IGST 900.
    _invoice(company_id, parties["intra"], "PINV-INTRA-1", amount=10000)
    _invoice(company_id, parties["inter"], "PINV-INTER-1", amount=5000)
    # Draft AP must be excluded; AR must not appear in inward.
    _invoice(company_id, parties["intra"], "PINV-DRAFT-1", amount=99999, status="draft")
    _invoice(company_id, parties["buyer"], "INV-OUT-1", amount=10000, invoice_type="ar")
    return company_id, _auth(company_id)


def test_inward_register_splits_intra_inter_and_excludes_draft():
    company_id, headers = _seeded()
    r = client.get(f"/api/v1/gst/inward?company_id={company_id}&from_date={TODAY}&to_date={TODAY}", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    numbers = [e["inv_no"] for e in data["invoices"]]
    assert numbers == ["PINV-INTRA-1", "PINV-INTER-1"]
    intra, inter = data["invoices"]
    assert (intra["cgst"], intra["sgst"], intra["igst"]) == ("900.00", "900.00", "0.00")
    assert (inter["cgst"], inter["sgst"], inter["igst"]) == ("0.00", "0.00", "900.00")
    assert inter["supplier_gstin"].startswith("27")
    totals = data["totals"]
    assert totals["invoice_count"] == 2
    assert totals["taxable_value"] == "15000.00"
    assert totals["tax"] == "2700.00"


def test_itc_summary_netting_and_carry_forward():
    company_id, headers = _seeded()
    r = client.get(f"/api/v1/gst/itc-summary?company_id={company_id}&from_date={TODAY}&to_date={TODAY}", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["itc"]["total"] == "2700.00"
    assert data["outward"]["total"] == "1800.00"  # one intra AR ₹10,000 @18%
    assert data["net_payable_total"] == "0.00"
    assert data["credit_carried_forward"] == "900.00"
    total_row = data["rows"][-1]
    assert total_row["head"] == "Total" and total_row["net_indicative"] == "-900.00"


def test_gstr3b_now_includes_itc_block():
    company_id, headers = _seeded()
    r = client.get(f"/api/v1/gst/gstr3b?company_id={company_id}&from_date={TODAY}&to_date={TODAY}", headers=headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total_tax"] == "1800.00"
    assert data["itc"] == {"cgst": "900.00", "sgst": "900.00", "igst": "900.00",
                            "cess": "0.00", "total": "2700.00", "inward_invoice_count": 2}
    assert data["net_payable"] == "0.00"
    assert data["credit_carried_forward"] == "900.00"


def test_inward_rejects_inverted_range_and_other_company():
    company_id, headers = _seeded()
    other_id, _ = _seed("ITC2")
    bad = client.get(f"/api/v1/gst/inward?company_id={company_id}&from_date={TODAY}&to_date=2000-01-01", headers=headers)
    assert bad.status_code == 400, bad.text
    cross = client.get(f"/api/v1/gst/inward?company_id={other_id}&from_date={TODAY}&to_date={TODAY}", headers=headers)
    assert cross.status_code == 403, cross.text
    summary_bad = client.get(f"/api/v1/gst/itc-summary?company_id={company_id}&from_date={TODAY}&to_date=2000-01-01", headers=headers)
    assert summary_bad.status_code == 400, summary_bad.text
