"""Read-only list endpoints added for the frontend revamp.

Covers GET /integration/posting-profiles, /number-sequences, /reports/runs,
/saved-reports/{id}/runs, /sales-deliveries and /goods-receipts: rows created
through the existing POSTs (or seeded where the POST is an operational flow)
are listed for their own company, cross-company reads are denied (403, the
existing require_company_access convention), and a read-only viewer can read
them (data:view, plus reports:view for /reports/runs per the neighbouring
report GETs) while a user without the required permission cannot.
"""
import json
import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import SessionLocal
from app.domain.models import (
    Company,
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrderLine,
    ReportRun,
    Role,
    RolePermission,
    SalesDelivery,
    SalesDeliveryLine,
    SalesOrderLine,
    User,
    UserRole,
)
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"
TODAY = date.today()
PROMISED = TODAY + timedelta(days=7)


def _seed_company(prefix: str):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency="INR")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="admin:*"))
        user = User(company_id=company.id, username="admin", display_name="Admin",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        return company.id, suffix


def _auth(company_id: int, username: str = "admin"):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": username,
                                                "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _login_as(company_id: int, permissions, role_code: str):
    """Create a least-privilege user in `company_id` (pattern from test_hr_payroll)."""
    username = f"{role_code}-{uuid.uuid4().hex[:6]}"
    with SessionLocal() as db:
        role = Role(company_id=company_id, code=role_code, name=role_code, system_role=True)
        db.add(role); db.flush()
        for perm in permissions:
            db.add(RolePermission(role_id=role.id, permission=perm))
        user = User(company_id=company_id, username=username, display_name=username,
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
    return _auth(company_id, username)


def _viewer(company_id: int):
    return _login_as(company_id, ("data:view",), "revamp_viewer")


def _post(url, payload, headers):
    r = client.post(url, json=payload, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def test_posting_profiles_and_number_sequences_list_scoped():
    a_id, suffix_a = _seed_company("LPPA")
    b_id, _ = _seed_company("LPPB")
    ha, hb = _auth(a_id), _auth(b_id)

    account_id = _post("/api/v1/accounts", {"company_id": a_id, "code": f"AR-{suffix_a}",
                                            "name": "Receivables", "account_type": "asset"}, ha)["id"]
    profile = _post("/api/v1/integration/posting-profiles",
                    {"company_id": a_id, "profile_type": "sales", "receivable_account_id": account_id}, ha)
    _post("/api/v1/integration/posting-profiles",
          {"company_id": a_id, "profile_type": "procurement"}, ha)
    seq_invoice = _post("/api/v1/number-sequences",
                        {"company_id": a_id, "document_type": "ar_invoice", "prefix": "INV",
                         "next_number": 7, "padding": 6}, ha)
    seq_order = _post("/api/v1/number-sequences",
                      {"company_id": a_id, "document_type": "sales_order", "prefix": "SO-"}, ha)

    profiles = client.get(f"/api/v1/integration/posting-profiles?company_id={a_id}", headers=ha)
    assert profiles.status_code == 200, profiles.text
    by_type = {row["profile_type"]: row for row in profiles.json()}
    assert by_type["sales"]["id"] == profile["id"]
    assert by_type["sales"]["receivable_account_id"] == account_id
    assert by_type["sales"]["company_id"] == a_id
    assert "procurement" in by_type

    sequences = client.get(f"/api/v1/number-sequences?company_id={a_id}", headers=ha)
    assert sequences.status_code == 200, sequences.text
    by_doc = {row["document_type"]: row for row in sequences.json()}
    assert by_doc["ar_invoice"]["id"] == seq_invoice["id"]
    assert by_doc["ar_invoice"]["next_number"] == 7
    assert by_doc["ar_invoice"]["padding"] == 6
    assert by_doc["sales_order"]["id"] == seq_order["id"]

    # The other tenant sees none of company A's rows, and is denied A's scope outright.
    assert client.get(f"/api/v1/integration/posting-profiles?company_id={b_id}", headers=hb).json() == []
    assert client.get(f"/api/v1/number-sequences?company_id={b_id}", headers=hb).json() == []
    assert client.get(f"/api/v1/integration/posting-profiles?company_id={a_id}", headers=hb).status_code == 403
    assert client.get(f"/api/v1/number-sequences?company_id={a_id}", headers=hb).status_code == 403

    # Read-only (data:view) viewer can read; a user without data:view cannot.
    viewer = _viewer(a_id)
    assert client.get(f"/api/v1/integration/posting-profiles?company_id={a_id}", headers=viewer).status_code == 200
    assert client.get(f"/api/v1/number-sequences?company_id={a_id}", headers=viewer).status_code == 200
    outsider = _login_as(a_id, ("sales:write",), "revamp_noview")
    assert client.get(f"/api/v1/number-sequences?company_id={a_id}", headers=outsider).status_code == 403


def test_goods_receipts_and_sales_deliveries_list_scoped():
    a_id, suffix = _seed_company("LPSA")
    b_id, _ = _seed_company("LPSB")
    ha, hb = _auth(a_id), _auth(b_id)

    supplier_id = _post("/api/v1/parties", {"company_id": a_id, "party_type": "supplier",
                                            "code": f"SUP-{suffix}", "name": "Supplier"}, ha)["id"]
    customer_id = _post("/api/v1/parties", {"company_id": a_id, "party_type": "customer",
                                            "code": f"CUS-{suffix}", "name": "Customer"}, ha)["id"]
    item_id = _post("/api/v1/items", {"company_id": a_id, "sku": f"IT-{suffix}", "name": "Widget"}, ha)["id"]
    warehouse_id = _post("/api/v1/warehouses", {"company_id": a_id, "code": f"WH-{suffix}",
                                                "name": "Main warehouse"}, ha)["id"]
    purchase_order = _post("/api/v1/purchase-orders", {
        "company_id": a_id, "supplier_id": supplier_id, "number": f"PO-{suffix}",
        "order_date": str(TODAY), "promised_date": str(PROMISED),
        "lines": [{"item_id": item_id, "description": "Widget", "quantity": 10, "unit_price": 50}],
    }, ha)
    sales_order = _post("/api/v1/sales-orders", {
        "company_id": a_id, "customer_id": customer_id, "number": f"SO-{suffix}",
        "order_date": str(TODAY), "promised_date": str(PROMISED),
        "lines": [{"item_id": item_id, "description": "Widget", "quantity": 4, "unit_price": 80}],
    }, ha)

    # Receipt/delivery rows seeded directly: the POST flows move stock and are
    # covered elsewhere; these read-only lists must surface the persisted rows.
    with SessionLocal() as db:
        po_line = db.scalar(select(PurchaseOrderLine).where(
            PurchaseOrderLine.order_id == purchase_order["id"]))
        so_line = db.scalar(select(SalesOrderLine).where(
            SalesOrderLine.order_id == sales_order["id"]))
        receipt = GoodsReceipt(
            company_id=a_id, purchase_order_id=purchase_order["id"], number=f"GRN-{suffix}",
            receipt_date=TODAY, warehouse_id=warehouse_id, status="posted", notes="revamp list test",
            lines=[GoodsReceiptLine(purchase_order_line_id=po_line.id, item_id=item_id,
                                    quantity=Decimal("10"))])
        delivery = SalesDelivery(
            company_id=a_id, sales_order_id=sales_order["id"], number=f"DEL-{suffix}",
            delivery_date=TODAY, warehouse_id=warehouse_id, status="posted", notes="revamp list test",
            lines=[SalesDeliveryLine(sales_order_line_id=so_line.id, item_id=item_id,
                                     quantity=Decimal("4"), unit_cost=Decimal("50"))])
        db.add_all([receipt, delivery]); db.commit()
        receipt_id, delivery_id = receipt.id, delivery.id

    receipts = client.get(f"/api/v1/goods-receipts?company_id={a_id}", headers=ha)
    assert receipts.status_code == 200, receipts.text
    rows = receipts.json()
    assert [row["id"] for row in rows] == [receipt_id]
    assert rows[0]["number"] == f"GRN-{suffix}"
    assert rows[0]["status"] == "posted"
    assert rows[0]["purchase_order_id"] == purchase_order["id"]
    assert rows[0]["lines"][0]["quantity"] == "10.0000" or rows[0]["lines"][0]["quantity"] == "10"
    filtered = client.get(
        f"/api/v1/goods-receipts?company_id={a_id}&purchase_order_id={purchase_order['id']}", headers=ha)
    assert [row["id"] for row in filtered.json()] == [receipt_id]

    deliveries = client.get(f"/api/v1/sales-deliveries?company_id={a_id}", headers=ha)
    assert deliveries.status_code == 200, deliveries.text
    rows = deliveries.json()
    assert [row["id"] for row in rows] == [delivery_id]
    assert rows[0]["number"] == f"DEL-{suffix}"
    assert rows[0]["status"] == "posted"
    assert rows[0]["sales_order_id"] == sales_order["id"]
    assert rows[0]["lines"][0]["item_id"] == item_id

    assert client.get(f"/api/v1/goods-receipts?company_id={b_id}", headers=hb).json() == []
    assert client.get(f"/api/v1/sales-deliveries?company_id={b_id}", headers=hb).json() == []
    assert client.get(f"/api/v1/goods-receipts?company_id={a_id}", headers=hb).status_code == 403
    assert client.get(f"/api/v1/sales-deliveries?company_id={a_id}", headers=hb).status_code == 403

    viewer = _viewer(a_id)
    assert client.get(f"/api/v1/goods-receipts?company_id={a_id}", headers=viewer).status_code == 200
    assert client.get(f"/api/v1/sales-deliveries?company_id={a_id}", headers=viewer).status_code == 200


def test_report_runs_and_saved_report_runs_list_scoped():
    a_id, suffix = _seed_company("LRRA")
    b_id, _ = _seed_company("LRRB")
    ha, hb = _auth(a_id), _auth(b_id)

    run_ids = [_post("/api/v1/reports/run",
                     {"company_id": a_id, "report_type": "trial_balance", "parameters": {}}, ha)["id"]
               for _ in range(2)]
    saved_one = _post("/api/v1/reports/saved",
                      {"company_id": a_id, "name": f"TB one {suffix}", "report_type": "trial_balance",
                       "parameters": {}}, ha)
    saved_two = _post("/api/v1/reports/saved",
                      {"company_id": a_id, "name": f"TB two {suffix}", "report_type": "trial_balance",
                       "parameters": {}}, ha)

    # Scheduler-style persisted runs linked to each saved report (POST /reports/run
    # is ad-hoc and carries no saved_report_id).
    with SessionLocal() as db:
        linked_one = ReportRun(company_id=a_id, saved_report_id=saved_one["id"],
                               report_type="trial_balance", parameters_json="{}", status="completed",
                               row_count=3, generated_by="scheduler",
                               result_json=json.dumps({"detail": []}))
        linked_two = ReportRun(company_id=a_id, saved_report_id=saved_two["id"],
                               report_type="trial_balance", parameters_json="{}", status="completed",
                               row_count=1, generated_by="scheduler",
                               result_json=json.dumps({"detail": []}))
        db.add_all([linked_one, linked_two]); db.commit()
        linked_one_id, linked_two_id = linked_one.id, linked_two.id

    runs = client.get(f"/api/v1/reports/runs?company_id={a_id}", headers=ha)
    assert runs.status_code == 200, runs.text
    rows = runs.json()
    assert {row["id"] for row in rows} == {*run_ids, linked_one_id, linked_two_id}
    # Latest first: the most recently seeded run leads the list.
    assert rows[0]["id"] == linked_two_id
    assert rows[0]["saved_report_id"] == saved_two["id"]
    assert rows[0]["report_type"] == "trial_balance"
    assert rows[0]["row_count"] == 1

    limited = client.get(f"/api/v1/reports/runs?company_id={a_id}&limit=2", headers=ha)
    assert len(limited.json()) == 2
    assert client.get(f"/api/v1/reports/runs?company_id={a_id}&limit=201", headers=ha).status_code == 422

    filtered = client.get(f"/api/v1/reports/runs?company_id={a_id}&saved_report_id={saved_one['id']}",
                          headers=ha)
    assert [row["id"] for row in filtered.json()] == [linked_one_id]

    saved_runs = client.get(f"/api/v1/saved-reports/{saved_one['id']}/runs", headers=ha)
    assert saved_runs.status_code == 200, saved_runs.text
    assert [row["id"] for row in saved_runs.json()] == [linked_one_id]
    assert client.get(f"/api/v1/saved-reports/{saved_two['id']}/runs?limit=1", headers=ha).json()[0]["id"] == linked_two_id
    assert client.get("/api/v1/saved-reports/999999/runs", headers=ha).status_code == 404

    assert client.get(f"/api/v1/reports/runs?company_id={b_id}", headers=hb).json() == []
    assert client.get(f"/api/v1/reports/runs?company_id={a_id}", headers=hb).status_code == 403
    assert client.get(f"/api/v1/saved-reports/{saved_one['id']}/runs", headers=hb).status_code == 403

    # /reports/* GETs require reports:view (authorization_policy + neighbouring
    # report GETs); /saved-reports/{id}/runs is a plain data:view list.
    viewer = _login_as(a_id, ("data:view", "reports:view"), "revamp_rviewer")
    viewer_runs = client.get(f"/api/v1/reports/runs?company_id={a_id}", headers=viewer)
    assert viewer_runs.status_code == 200, viewer_runs.text
    assert client.get(f"/api/v1/saved-reports/{saved_one['id']}/runs", headers=viewer).status_code == 200
    data_only = _login_as(a_id, ("data:view",), "revamp_dataonly")
    assert client.get(f"/api/v1/reports/runs?company_id={a_id}", headers=data_only).status_code == 403
    assert client.get(f"/api/v1/saved-reports/{saved_one['id']}/runs", headers=data_only).status_code == 200
    outsider = _login_as(a_id, ("sales:write",), "revamp_noview")
    assert client.get(f"/api/v1/reports/runs?company_id={a_id}", headers=outsider).status_code == 403
    assert client.get(f"/api/v1/saved-reports/{saved_one['id']}/runs", headers=outsider).status_code == 403
