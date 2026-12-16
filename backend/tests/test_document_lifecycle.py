"""Phase 2C document-lifecycle coverage: cancel transitions for operational documents."""
import uuid
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import (
    Account,
    AuditEvent,
    BillOfMaterial,
    BillOfMaterialLine,
    Company,
    InventoryBalance,
    Item,
    JournalEntry,
    Party,
    PostingProfile,
    PurchaseOrder,
    Role,
    RolePermission,
    SalesOrder,
    StockTransfer,
    User,
    UserRole,
    Warehouse,
    WorkOrder,
)
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"
TODAY = str(date.today())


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
        customer = Party(company_id=company.id, party_type="customer", code=f"CUST-{suffix}",
                         name="Lifecycle Customer", credit_limit=10_000_000)
        supplier = Party(company_id=company.id, party_type="supplier", code=f"SUP-{suffix}", name="Lifecycle Supplier")
        item = Item(company_id=company.id, sku=f"SKU-{suffix}", name="Widget", unit="EA")
        component = Item(company_id=company.id, sku=f"CMP-{suffix}", name="Component", unit="EA")
        wh1 = Warehouse(company_id=company.id, code=f"WH1-{suffix}", name="Main")
        wh2 = Warehouse(company_id=company.id, code=f"WH2-{suffix}", name="Overflow")
        db.add_all([customer, supplier, item, component, wh1, wh2]); db.flush()
        bom = BillOfMaterial(company_id=company.id, item_id=item.id, revision=1)
        db.add(bom); db.flush()
        db.add(BillOfMaterialLine(bom_id=bom.id, component_id=component.id, quantity=3))
        db.commit()
        ids = {"customer": customer.id, "supplier": supplier.id, "item": item.id,
               "component": component.id, "wh1": wh1.id, "wh2": wh2.id, "bom": bom.id, "admin": user.id}
        return company.id, suffix, ids


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _line(item_id):
    return {"item_id": item_id, "description": "Widget", "quantity": 2, "unit_price": 500, "tax_rate": 0}


def test_sales_quote_cancel_lifecycle():
    company_id, suffix, ids = _seed("LCQ")
    other_id, _, _ = _seed("LCQO")
    headers, other_headers = _auth(company_id), _auth(other_id)

    created = client.post("/api/v1/sales-quotes", json={
        "company_id": company_id, "customer_id": ids["customer"], "number": f"SQ-{suffix}",
        "quote_date": TODAY, "valid_until": TODAY, "lines": [_line(ids["item"])],
    }, headers=headers)
    assert created.status_code == 200, created.text
    quote_id = created.json()["id"]

    assert client.post(f"/api/v1/sales-quotes/{quote_id}/cancel", json={}, headers=other_headers).status_code == 403

    cancelled = client.post(f"/api/v1/sales-quotes/{quote_id}/cancel", json={}, headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    # Terminal: cannot cancel again, cannot send a cancelled quote.
    assert client.post(f"/api/v1/sales-quotes/{quote_id}/cancel", json={}, headers=headers).status_code == 409
    assert client.post(f"/api/v1/sales-quotes/{quote_id}/send", json={}, headers=headers).status_code == 409


def test_sales_order_cancel_and_audit():
    company_id, suffix, ids = _seed("LCSO")
    headers = _auth(company_id)

    created = client.post("/api/v1/sales-orders", json={
        "company_id": company_id, "customer_id": ids["customer"], "number": f"SO-{suffix}",
        "order_date": TODAY, "promised_date": TODAY, "lines": [_line(ids["item"])],
    }, headers=headers)
    assert created.status_code == 200, created.text
    order_id = created.json()["id"]

    confirmed = client.post(f"/api/v1/sales-orders/{order_id}/confirm", json={}, headers=headers)
    assert confirmed.status_code == 200, confirmed.text

    cancelled = client.post(f"/api/v1/sales-orders/{order_id}/cancel", json={}, headers=headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"

    with SessionLocal() as db:
        event = db.query(AuditEvent).filter_by(
            company_id=company_id, action="cancel", entity_type="sales_order", entity_id=str(order_id)).one()
        assert event.actor == str(ids["admin"])

    # A delivered order can no longer be cancelled.
    with SessionLocal() as db:
        delivered = SalesOrder(company_id=company_id, customer_id=ids["customer"], number=f"SO-{suffix}-D",
                               order_date=date.today(), promised_date=date.today(), currency="INR", status="delivered")
        db.add(delivered); db.commit()
        delivered_id = delivered.id
    assert client.post(f"/api/v1/sales-orders/{delivered_id}/cancel", json={}, headers=headers).status_code == 409


def test_procurement_cancel_lifecycle():
    company_id, suffix, ids = _seed("LCPR")
    headers = _auth(company_id)

    pr = client.post("/api/v1/purchase-requests", json={
        "company_id": company_id, "number": f"PR-{suffix}", "request_date": TODAY, "required_date": TODAY,
        "lines": [{"item_id": ids["item"], "description": "Widget", "quantity": 5}],
    }, headers=headers)
    assert pr.status_code == 200, pr.text
    assert client.post(f"/api/v1/purchase-requests/{pr.json()['id']}/submit", json={}, headers=headers).status_code == 200
    cancelled_pr = client.post(f"/api/v1/purchase-requests/{pr.json()['id']}/cancel", json={}, headers=headers)
    assert cancelled_pr.status_code == 200, cancelled_pr.text
    assert cancelled_pr.json()["status"] == "cancelled"

    rfq = client.post("/api/v1/rfqs", json={
        "company_id": company_id, "number": f"RFQ-{suffix}", "rfq_date": TODAY, "response_due": TODAY,
        "lines": [{"item_id": ids["item"], "description": "Widget", "quantity": 5}],
    }, headers=headers)
    assert rfq.status_code == 200, rfq.text
    assert client.post(f"/api/v1/rfqs/{rfq.json()['id']}/issue", json={}, headers=headers).status_code == 200
    cancelled_rfq = client.post(f"/api/v1/rfqs/{rfq.json()['id']}/cancel", json={}, headers=headers)
    assert cancelled_rfq.status_code == 200, cancelled_rfq.text
    assert cancelled_rfq.json()["status"] == "cancelled"

    po = client.post("/api/v1/purchase-orders", json={
        "company_id": company_id, "supplier_id": ids["supplier"], "number": f"PO-{suffix}",
        "order_date": TODAY, "promised_date": TODAY, "lines": [_line(ids["item"])],
    }, headers=headers)
    assert po.status_code == 200, po.text
    assert client.post(f"/api/v1/purchase-orders/{po.json()['id']}/confirm", json={}, headers=headers).status_code == 200
    cancelled_po = client.post(f"/api/v1/purchase-orders/{po.json()['id']}/cancel", json={}, headers=headers)
    assert cancelled_po.status_code == 200, cancelled_po.text
    assert cancelled_po.json()["status"] == "cancelled"

    # A received PO cannot be cancelled.
    with SessionLocal() as db:
        received = PurchaseOrder(company_id=company_id, supplier_id=ids["supplier"], number=f"PO-{suffix}-R",
                                 order_date=date.today(), promised_date=date.today(), currency="INR", status="received")
        db.add(received); db.commit()
        received_id = received.id
    assert client.post(f"/api/v1/purchase-orders/{received_id}/cancel", json={}, headers=headers).status_code == 409


def test_stock_transfer_and_work_order_cancel():
    company_id, suffix, ids = _seed("LCWO")
    headers = _auth(company_id)

    transfer = client.post("/api/v1/stock-transfers", json={
        "company_id": company_id, "number": f"ST-{suffix}", "transfer_date": TODAY,
        "source_warehouse_id": ids["wh1"], "destination_warehouse_id": ids["wh2"],
        "lines": [{"item_id": ids["item"], "quantity": 3}],
    }, headers=headers)
    assert transfer.status_code == 200, transfer.text
    cancelled_transfer = client.post(f"/api/v1/stock-transfers/{transfer.json()['id']}/cancel", json={}, headers=headers)
    assert cancelled_transfer.status_code == 200, cancelled_transfer.text
    assert cancelled_transfer.json()["status"] == "cancelled"

    with SessionLocal() as db:
        posted = StockTransfer(company_id=company_id, number=f"ST-{suffix}-P", transfer_date=date.today(),
                               source_warehouse_id=ids["wh1"], destination_warehouse_id=ids["wh2"], status="posted")
        db.add(posted); db.commit()
        posted_id = posted.id
    assert client.post(f"/api/v1/stock-transfers/{posted_id}/cancel", json={}, headers=headers).status_code == 409

    wo = client.post("/api/v1/work-orders", json={
        "company_id": company_id, "number": f"WO-{suffix}", "bom_id": ids["bom"],
        "planned_date": TODAY, "quantity": 10,
    }, headers=headers)
    assert wo.status_code == 200, wo.text
    cancelled_wo = client.post(f"/api/v1/work-orders/{wo.json()['id']}/cancel", json={}, headers=headers)
    assert cancelled_wo.status_code == 200, cancelled_wo.text
    assert cancelled_wo.json()["status"] == "cancelled"

    with SessionLocal() as db:
        completed = WorkOrder(company_id=company_id, number=f"WO-{suffix}-C", bom_id=ids["bom"],
                              planned_date=date.today(), quantity=1, status="completed")
        db.add(completed); db.commit()
        completed_id = completed.id
    assert client.post(f"/api/v1/work-orders/{completed_id}/cancel", json={}, headers=headers).status_code == 409


# --- GRN / delivery voiding and work-order issue/receipt (Phase 2C) ---
def _balance(company_id, item_id, warehouse_id):
    with SessionLocal() as db:
        row = db.query(InventoryBalance).filter_by(
            company_id=company_id, item_id=item_id, warehouse_id=warehouse_id).first()
        return (Decimal(row.on_hand_quantity), Decimal(row.inventory_value)) if row else (Decimal("0"), Decimal("0"))


def _seed_gl_profiles(company_id):
    """Inventory/clearing/expense accounts + procurement profile for manufacturing GL."""
    with SessionLocal() as db:
        inv = Account(company_id=company_id, code="1200", name="Inventory", account_type="asset")
        clearing = Account(company_id=company_id, code="9000", name="Bank Clearing", account_type="asset")
        expense = Account(company_id=company_id, code="6000", name="Operating Expenses", account_type="expense")
        db.add_all([inv, clearing, expense]); db.flush()
        db.add(PostingProfile(company_id=company_id, profile_type="procurement",
                              payable_account_id=expense.id,
                              inventory_account_id=inv.id, clearing_account_id=clearing.id,
                              expense_account_id=expense.id))
        # Sales profile too so subledger sync's both-profiles gate passes.
        db.add(PostingProfile(company_id=company_id, profile_type="sales",
                              receivable_account_id=inv.id, revenue_account_id=expense.id,
                              inventory_account_id=inv.id, clearing_account_id=clearing.id))
        db.commit()
        return inv.id, clearing.id, expense.id


def _receive(company_id, suffix, ids, headers, item_id, quantity, unit_price="20"):
    from app.domain.models import PurchaseOrderLine

    po = client.post("/api/v1/purchase-orders", json={
        "company_id": company_id, "supplier_id": ids["supplier"], "number": f"PO-{suffix}-{uuid.uuid4().hex[:4]}",
        "order_date": TODAY, "promised_date": TODAY,
        "lines": [{"item_id": item_id, "description": "Stock", "quantity": quantity,
                   "unit_price": unit_price, "tax_rate": 0}],
    }, headers=headers)
    assert po.status_code == 200, po.text
    po_id = po.json()["id"]
    assert client.post(f"/api/v1/purchase-orders/{po_id}/confirm", json={}, headers=headers).status_code == 200
    with SessionLocal() as db:
        line_id = db.query(PurchaseOrderLine).filter_by(order_id=po_id).one().id
    receipt = client.post(f"/api/v1/purchase-orders/{po_id}/receipts", json={
        "number": f"GRN-{suffix}-{uuid.uuid4().hex[:4]}", "receipt_date": TODAY,
        "warehouse_id": ids["wh1"], "lines": [{"purchase_order_line_id": line_id, "quantity": quantity}],
    }, headers=headers)
    assert receipt.status_code == 200, receipt.text
    return po_id, receipt.json()["id"], line_id


def test_void_goods_receipt_restores_stock_and_po_quantity():
    from app.domain.models import PurchaseOrderLine

    company_id, suffix, ids = _seed("VG")
    other_id, _, _ = _seed("VGO")
    headers, other_headers = _auth(company_id), _auth(other_id)
    po_id, receipt_id, line_id = _receive(company_id, suffix, ids, headers, ids["item"], 5)

    on_hand, value = _balance(company_id, ids["item"], ids["wh1"])
    assert on_hand == 5
    assert value == Decimal("100.00")
    with SessionLocal() as db:
        assert Decimal(db.get(PurchaseOrderLine, line_id).received_quantity) == 5

    assert client.post(f"/api/v1/goods-receipts/{receipt_id}/void", json={}, headers=other_headers).status_code == 403

    voided = client.post(f"/api/v1/goods-receipts/{receipt_id}/void", json={}, headers=headers)
    assert voided.status_code == 200, voided.text
    assert voided.json()["status"] == "voided"
    on_hand, value = _balance(company_id, ids["item"], ids["wh1"])
    assert on_hand == 0
    assert value == Decimal("0")
    with SessionLocal() as db:
        assert Decimal(db.get(PurchaseOrderLine, line_id).received_quantity) == 0
        assert db.get(PurchaseOrder, po_id).status == "confirmed"

    assert client.post(f"/api/v1/goods-receipts/{receipt_id}/void", json={}, headers=headers).status_code == 409


def test_void_goods_receipt_blocked_by_consumed_stock_and_posted_gl():
    from app.domain.models import InventoryBalance, JournalEntry

    company_id, suffix, ids = _seed("VG2")
    headers = _auth(company_id)
    _, receipt_id, _ = _receive(company_id, suffix, ids, headers, ids["item"], 5)

    # Stock partially consumed -> the receipt cannot be restored.
    with SessionLocal() as db:
        balance = db.query(InventoryBalance).filter_by(
            company_id=company_id, item_id=ids["item"], warehouse_id=ids["wh1"]).one()
        balance.on_hand_quantity = Decimal("2"); db.commit()
    blocked = client.post(f"/api/v1/goods-receipts/{receipt_id}/void", json={}, headers=headers)
    assert blocked.status_code == 409, blocked.text

    with SessionLocal() as db:
        balance = db.query(InventoryBalance).filter_by(
            company_id=company_id, item_id=ids["item"], warehouse_id=ids["wh1"]).one()
        balance.on_hand_quantity = Decimal("5"); db.commit()

    # A posted GL journal for the receipt blocks voiding until it is reversed.
    with SessionLocal() as db:
        journal = JournalEntry(company_id=company_id, reference=f"GRN-{receipt_id}", status="posted",
                               source_type="goods_receipt", source_id=str(receipt_id))
        db.add(journal); db.commit(); journal_id = journal.id
    blocked = client.post(f"/api/v1/goods-receipts/{receipt_id}/void", json={}, headers=headers)
    assert blocked.status_code == 409, blocked.text

    with SessionLocal() as db:
        db.get(JournalEntry, journal_id).status = "reversed"; db.commit()
    allowed = client.post(f"/api/v1/goods-receipts/{receipt_id}/void", json={}, headers=headers)
    assert allowed.status_code == 200, allowed.text


def test_void_sales_delivery_restores_stock_and_order_status():
    from app.domain.models import SalesDelivery, SalesOrderLine

    company_id, suffix, ids = _seed("VD")
    other_id, _, _ = _seed("VDO")
    headers, other_headers = _auth(company_id), _auth(other_id)
    _receive(company_id, suffix, ids, headers, ids["item"], 10)

    so = client.post("/api/v1/sales-orders", json={
        "company_id": company_id, "customer_id": ids["customer"], "number": f"SO-{suffix}",
        "order_date": TODAY, "promised_date": TODAY,
        "lines": [{"item_id": ids["item"], "description": "Widget", "quantity": 4, "unit_price": 500, "tax_rate": 0}],
    }, headers=headers)
    assert so.status_code == 200, so.text
    so_id = so.json()["id"]
    assert client.post(f"/api/v1/sales-orders/{so_id}/confirm", json={}, headers=headers).status_code == 200
    with SessionLocal() as db:
        so_line_id = db.query(SalesOrderLine).filter_by(order_id=so_id).one().id

    delivered = client.post(f"/api/v1/sales-orders/{so_id}/deliver", json={
        "number": f"DN-{suffix}", "delivery_date": TODAY, "warehouse_id": ids["wh1"],
        "idempotency_key": f"deliver-{suffix}", "lines": [{"sales_order_line_id": so_line_id, "quantity": 4}],
    }, headers=headers)
    assert delivered.status_code == 200, delivered.text
    delivery_id = delivered.json()["id"]
    assert delivered.json()["order_status"] == "delivered"
    assert _balance(company_id, ids["item"], ids["wh1"])[0] == 6

    assert client.post(f"/api/v1/sales-deliveries/{delivery_id}/void", json={}, headers=other_headers).status_code == 403

    voided = client.post(f"/api/v1/sales-deliveries/{delivery_id}/void", json={}, headers=headers)
    assert voided.status_code == 200, voided.text
    assert voided.json()["status"] == "voided"
    assert voided.json()["order_status"] == "confirmed"
    on_hand, _ = _balance(company_id, ids["item"], ids["wh1"])
    assert on_hand == 10
    with SessionLocal() as db:
        assert db.get(SalesDelivery, delivery_id).status == "voided"
    assert client.post(f"/api/v1/sales-deliveries/{delivery_id}/void", json={}, headers=headers).status_code == 409


def test_work_order_issue_and_receipt():
    company_id, suffix, ids = _seed("WOM")
    other_id, _, _ = _seed("WOMO")
    headers, other_headers = _auth(company_id), _auth(other_id)
    _seed_gl_profiles(company_id)
    _receive(company_id, suffix, ids, headers, ids["component"], 12, unit_price="10")

    wo = client.post("/api/v1/work-orders", json={
        "company_id": company_id, "number": f"WO-{suffix}", "bom_id": ids["bom"],
        "planned_date": TODAY, "quantity": 2,
    }, headers=headers)
    assert wo.status_code == 200, wo.text
    wo_id = wo.json()["id"]

    issue_payload = {"warehouse_id": ids["wh1"], "lines": [{"item_id": ids["component"], "quantity": 6}]}
    assert client.post(f"/api/v1/work-orders/{wo_id}/issue", json=issue_payload, headers=other_headers).status_code == 403

    # Only BOM components may be issued, and never beyond available stock.
    wrong = client.post(f"/api/v1/work-orders/{wo_id}/issue", json={
        "warehouse_id": ids["wh1"], "lines": [{"item_id": ids["item"], "quantity": 1}]}, headers=headers)
    assert wrong.status_code == 404, wrong.text
    too_much = client.post(f"/api/v1/work-orders/{wo_id}/issue", json={
        "warehouse_id": ids["wh1"], "lines": [{"item_id": ids["component"], "quantity": 100}]}, headers=headers)
    assert too_much.status_code == 409, too_much.text

    issued = client.post(f"/api/v1/work-orders/{wo_id}/issue", json=issue_payload, headers=headers)
    assert issued.status_code == 200, issued.text
    assert issued.json()["wip_cost"] == "60.00"
    assert _balance(company_id, ids["component"], ids["wh1"])[0] == 6

    received = client.post(f"/api/v1/work-orders/{wo_id}/receipt", json={"warehouse_id": ids["wh1"]}, headers=headers)
    assert received.status_code == 200, received.text
    assert received.json()["status"] == "completed"
    assert received.json()["unit_cost"] == "30.00"
    finished_on_hand, finished_value = _balance(company_id, ids["item"], ids["wh1"])
    assert finished_on_hand == 2
    assert finished_value == Decimal("60.00")
    with SessionLocal() as db:
        wo_row = db.get(WorkOrder, wo_id)
        assert wo_row.status == "completed"
        assert Decimal(wo_row.wip_cost) == 0

    # A completed work order accepts no further issues.
    assert client.post(f"/api/v1/work-orders/{wo_id}/issue", json=issue_payload, headers=headers).status_code == 409


def _journal_lines(entry_id):
    with SessionLocal() as db:
        entry = db.get(JournalEntry, entry_id)
        return [(line.account_id, Decimal(line.debit), Decimal(line.credit)) for line in entry.lines]


def test_work_order_postings_hit_gl():
    """Issue: Dr clearing(WIP) / Cr inventory. Receipt: Dr FG inventory / Cr clearing."""
    company_id, suffix, ids = _seed("WOGL")
    headers = _auth(company_id)
    inv_id, clearing_id, _expense_id = _seed_gl_profiles(company_id)
    _receive(company_id, suffix, ids, headers, ids["component"], 12, unit_price="10")

    wo = client.post("/api/v1/work-orders", json={
        "company_id": company_id, "number": f"WO-{suffix}", "bom_id": ids["bom"],
        "planned_date": TODAY, "quantity": 2,
    }, headers=headers)
    assert wo.status_code == 200, wo.text
    wo_id = wo.json()["id"]

    issued = client.post(f"/api/v1/work-orders/{wo_id}/issue", json={
        "warehouse_id": ids["wh1"], "lines": [{"item_id": ids["component"], "quantity": 6}],
    }, headers=headers)
    assert issued.status_code == 200, issued.text
    with SessionLocal() as db:
        issue_entry = db.query(JournalEntry).filter_by(
            company_id=company_id, source_type="work_order_issue").one()
    lines = {acct: (d, c) for acct, d, c in _journal_lines(issue_entry.id)}
    assert lines[clearing_id][0] == Decimal("60.00")   # Dr clearing (WIP)
    assert lines[inv_id][1] == Decimal("60.00")        # Cr inventory

    received = client.post(f"/api/v1/work-orders/{wo_id}/receipt", json={"warehouse_id": ids["wh1"]}, headers=headers)
    assert received.status_code == 200, received.text
    with SessionLocal() as db:
        receipt_entry = db.query(JournalEntry).filter_by(
            company_id=company_id, source_type="work_order_receipt").one()
    lines = {acct: (d, c) for acct, d, c in _journal_lines(receipt_entry.id)}
    assert lines[inv_id][0] == Decimal("60.00")        # Dr finished-goods inventory
    assert lines[clearing_id][1] == Decimal("60.00")   # Cr clearing (WIP relieved)

    # GRN stock reaches GL via subledger sync; afterwards inventory GL holds
    # the remaining components (60) plus finished goods (60), clearing nets 0.
    sync = client.post("/api/v1/finance/subledger/sync", json={"company_id": company_id}, headers=headers)
    assert sync.status_code == 200, sync.text
    balances = {row["code"]: row for row in client.get(
        f"/api/v1/trial-balance?company_id={company_id}", headers=headers).json()}
    assert float(balances["1200"]["balance"]) == 120.0
    assert float(balances["9000"]["balance"]) == 0.0


def test_work_order_issue_without_profile_rolls_back():
    """Without inventory/clearing accounts the issue fails 409 atomically:
    no stock movement, no WIP, no journal."""
    company_id, suffix, ids = _seed("WONP")
    headers = _auth(company_id)
    _receive(company_id, suffix, ids, headers, ids["component"], 12, unit_price="10")

    wo = client.post("/api/v1/work-orders", json={
        "company_id": company_id, "number": f"WO-{suffix}", "bom_id": ids["bom"],
        "planned_date": TODAY, "quantity": 2,
    }, headers=headers)
    assert wo.status_code == 200, wo.text
    wo_id = wo.json()["id"]

    blocked = client.post(f"/api/v1/work-orders/{wo_id}/issue", json={
        "warehouse_id": ids["wh1"], "lines": [{"item_id": ids["component"], "quantity": 6}],
    }, headers=headers)
    assert blocked.status_code == 409, blocked.text
    assert _balance(company_id, ids["component"], ids["wh1"])[0] == 12
    with SessionLocal() as db:
        assert Decimal(db.get(WorkOrder, wo_id).wip_cost or 0) == 0
        assert db.query(JournalEntry).filter_by(company_id=company_id, source_type="work_order_issue").count() == 0

    _seed_gl_profiles(company_id)
    issued = client.post(f"/api/v1/work-orders/{wo_id}/issue", json={
        "warehouse_id": ids["wh1"], "lines": [{"item_id": ids["component"], "quantity": 6}],
    }, headers=headers)
    assert issued.status_code == 200, issued.text
    assert _balance(company_id, ids["component"], ids["wh1"])[0] == 6
