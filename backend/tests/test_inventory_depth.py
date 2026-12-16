"""Phase 2C inventory depth: lot/expiry register, cycle counts, FIFO costing."""
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.inventory_rules import consume_fifo, fifo_value
from app.domain.models import (
    Company,
    InventoryBalance,
    Item,
    Role,
    RolePermission,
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
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency="INR")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="admin:*"))
        user = User(company_id=company.id, username="admin", display_name="Admin",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        item = Item(company_id=company.id, sku=f"SKU-{suffix}", name="Tracked widget", unit="EA")
        wh = Warehouse(company_id=company.id, code=f"WH-{suffix}", name="Main")
        db.add_all([item, wh]); db.flush()
        db.commit()
        return company.id, user.id, item.id, wh.id


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _policy(company_id, item_id, wh_id, headers, costing="fifo", tracking="lot"):
    r = client.post("/api/v1/inventory/policies", json={
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "tracking_mode": tracking, "costing_method": costing,
    }, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _receive(company_id, item_id, wh_id, headers, quantity, unit_cost, lot=None, expiry=None):
    body = {
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "movement_type": "receipt", "movement_date": str(TODAY),
        "quantity": quantity, "unit_cost": unit_cost,
    }
    if lot is not None: body["lot_number"] = lot
    if expiry is not None: body["expiry_date"] = expiry
    r = client.post("/api/v1/inventory/movements", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _balance(company_id, item_id, wh_id):
    with SessionLocal() as db:
        row = db.query(InventoryBalance).filter_by(
            company_id=company_id, item_id=item_id, warehouse_id=wh_id).one()
        return Decimal(row.on_hand_quantity), Decimal(row.average_cost), Decimal(row.inventory_value)


# ---- pure rules ----
def test_fifo_rules():
    layers = [(Decimal("10"), Decimal("5")), (Decimal("10"), Decimal("7"))]
    consumed, value = consume_fifo(layers, Decimal("12"))
    assert consumed == [(Decimal("10"), Decimal("5")), (Decimal("2"), Decimal("7"))]
    assert value == Decimal("64")
    assert fifo_value([(Decimal("8"), Decimal("7"))]) == Decimal("56")
    with pytest.raises(ValueError, match="exceeds"):
        consume_fifo(layers, Decimal("25"))


# ---- API ----
def test_fifo_receipt_and_issue_updates_lots_and_balance():
    company_id, _user_id, item_id, wh_id = _seed("FIFO")
    headers = _auth(company_id)
    _policy(company_id, item_id, wh_id, headers, costing="fifo", tracking="lot")

    _receive(company_id, item_id, wh_id, headers, 10, 5, lot="L1", expiry=str(TODAY + timedelta(days=90)))
    _receive(company_id, item_id, wh_id, headers, 10, 7, lot="L2", expiry=str(TODAY + timedelta(days=30)))

    on_hand, avg, value = _balance(company_id, item_id, wh_id)
    assert on_hand == 20
    assert value == Decimal("120.00")
    assert avg == Decimal("6.00")

    lots = client.get(f"/api/v1/inventory/lots?company_id={company_id}", headers=headers)
    assert lots.status_code == 200, lots.text
    by_code = {lot["lot_number"]: lot for lot in lots.json()}
    assert by_code["L1"]["remaining_quantity"] == "10.0000"
    assert by_code["L2"]["remaining_quantity"] == "10.0000"
    assert by_code["L1"]["expiry_date"] == str(TODAY + timedelta(days=90))

    issued = client.post("/api/v1/inventory/movements", json={
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "movement_type": "issue", "movement_date": str(TODAY), "quantity": 12,
    }, headers=headers)
    assert issued.status_code == 200, issued.text
    assert issued.json()["movement_value"] == "64.00"
    assert issued.json()["unit_cost"] == "5.33"
    assert issued.json()["costing_method"] == "fifo"

    on_hand, avg, value = _balance(company_id, item_id, wh_id)
    assert on_hand == 8
    assert value == Decimal("56.00")
    assert avg == Decimal("7.00")
    lots = client.get(f"/api/v1/inventory/lots?company_id={company_id}", headers=headers).json()
    by_code = {lot["lot_number"]: lot for lot in lots}
    assert by_code["L1"]["remaining_quantity"] == "0.0000"
    assert by_code["L2"]["remaining_quantity"] == "8.0000"

    # Over-issue fails atomically.
    blocked = client.post("/api/v1/inventory/movements", json={
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "movement_type": "issue", "movement_date": str(TODAY), "quantity": 50,
    }, headers=headers)
    assert blocked.status_code == 409, blocked.text
    assert _balance(company_id, item_id, wh_id)[0] == 8


def test_lot_register_create_and_expiry_listing():
    company_id, _user_id, item_id, wh_id = _seed("LOT")
    headers = _auth(company_id)
    _policy(company_id, item_id, wh_id, headers, costing="fifo", tracking="lot")

    created = client.post("/api/v1/inventory/lots", json={
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "lot_number": "EXP-1", "initial_quantity": 6, "unit_cost": 4,
        "expiry_date": str(TODAY + timedelta(days=10)),
    }, headers=headers)
    assert created.status_code == 200, created.text
    assert created.json()["remaining_quantity"] == "6.0000"

    duplicate = client.post("/api/v1/inventory/lots", json={
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "lot_number": "EXP-1", "initial_quantity": 1, "unit_cost": 4,
    }, headers=headers)
    assert duplicate.status_code == 409, duplicate.text

    expiring = client.get(
        f"/api/v1/inventory/lots?company_id={company_id}&expiring_within_days=30", headers=headers)
    assert expiring.status_code == 200
    assert any(lot["lot_number"] == "EXP-1" and lot["days_to_expiry"] == 10 for lot in expiring.json())


def test_cycle_count_adjusts_to_counted_quantity():
    company_id, _user_id, item_id, wh_id = _seed("CYC")
    headers = _auth(company_id)
    _policy(company_id, item_id, wh_id, headers, costing="weighted_average", tracking="none")
    _receive(company_id, item_id, wh_id, headers, 20, 10)
    assert _balance(company_id, item_id, wh_id)[0] == 20

    counted = client.post("/api/v1/inventory/cycle-counts", json={
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "counted_quantity": 17, "count_date": str(TODAY),
    }, headers=headers)
    assert counted.status_code == 200, counted.text
    result = counted.json()
    assert result["system_quantity"] == "20.0000"
    assert result["variance_quantity"] == "-3.0000"
    assert result["variance_value"] == "-30.00"
    assert result["counted_quantity"] == "17.0000"
    assert _balance(company_id, item_id, wh_id)[0] == 17

    # Re-counting the same quantity is a no-op adjustment.
    again = client.post("/api/v1/inventory/cycle-counts", json={
        "company_id": company_id, "item_id": item_id, "warehouse_id": wh_id,
        "counted_quantity": 17, "count_date": str(TODAY),
    }, headers=headers)
    assert again.json()["variance_quantity"] == "0.0000"
    assert again.json()["movement_id"] is None

    counts = client.get(f"/api/v1/inventory/cycle-counts?company_id={company_id}", headers=headers)
    assert counts.status_code == 200
    assert len(counts.json()) == 2


def test_inventory_depth_tenant_isolation():
    company_id, _, item_id, wh_id = _seed("ISOA")
    other_id, _, other_item, other_wh = _seed("ISOB")
    headers, other_headers = _auth(company_id), _auth(other_id)
    _policy(company_id, item_id, wh_id, headers)

    assert client.get(f"/api/v1/inventory/lots?company_id={company_id}", headers=other_headers).status_code == 403
    assert client.get(f"/api/v1/inventory/cycle-counts?company_id={company_id}", headers=other_headers).status_code == 403
    denied = client.post("/api/v1/inventory/lots", json={
        "company_id": company_id, "item_id": other_item, "warehouse_id": other_wh,
        "lot_number": "X", "initial_quantity": 1, "unit_cost": 1,
    }, headers=other_headers)
    assert denied.status_code == 403, denied.text
