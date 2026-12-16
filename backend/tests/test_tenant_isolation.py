"""Tenant isolation proof: company A cannot see or modify company B data."""
import uuid

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import Company, Item, Role, RolePermission, User, UserRole
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)


def _auth(company_id: int, username: str, password: str):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _seed_company_with_admin(db, code: str, username: str = "admin", perms=("admin:*",)):
    suffix = uuid.uuid4().hex[:6]
    company = Company(code=f"{code}-{suffix}", name=code.title(), base_currency="INR")
    db.add(company); db.flush()
    role = Role(company_id=company.id, code="company_admin", name="Company Administrator", system_role=True)
    db.add(role); db.flush()
    for p in perms:
        db.add(RolePermission(role_id=role.id, permission=p))
    user = User(company_id=company.id, username=username, display_name="Admin", password_hash=hash_password("Admin@123456"))
    db.add(user); db.flush()
    db.add(UserRole(user_id=user.id, role_id=role.id))
    db.commit()
    return company


def test_company_admin_wildcard_cannot_cross_tenant():
    """Regression (2026-12-10 audit): a company admin holding 'admin:*' is
    tenant-bound like every other company user. Only 'super_admin:*' (platform)
    may cross companies. The authorization middleware previously treated
    'admin:*' as a cross-company bypass, and the warehouse/item endpoints
    repeated that mistake inline, so a company admin could read and write
    any other tenant by changing company_id."""
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        victim = _seed_company_with_admin(db, f"WLK-A-{suffix}")
        attacker = _seed_company_with_admin(db, f"WLK-B-{suffix}", perms=("admin:*",))
        db.add(Item(company_id=victim.id, sku=f"WLK-{suffix}", name="Victim item"))
        db.commit()
        victim_id, attacker_id = victim.id, attacker.id

    h = _auth(attacker_id, "admin", "Admin@123456")

    # Query-param read across tenants must be denied.
    r = client.get(f"/api/v1/items?company_id={victim_id}", headers=h)
    assert r.status_code == 403, r.text

    # Body-company write across tenants must be denied and persist nothing.
    r = client.post("/api/v1/items", json={"company_id": victim_id, "sku": f"WX-{suffix}", "name": "sneak"}, headers=h)
    assert r.status_code == 403, r.text
    r = client.post("/api/v1/warehouses", json={"company_id": victim_id, "code": f"WX{suffix[:6]}", "name": "sneak"}, headers=h)
    assert r.status_code == 403, r.text
    with SessionLocal() as db:
        assert not db.query(Item).filter(Item.sku == f"WX-{suffix}").first()

    # Query-param write (CRM task) across tenants must be denied.
    r = client.post(f"/api/v1/tasks?company_id={victim_id}&title=sneak", headers=h)
    assert r.status_code == 403, r.text


def test_super_admin_cross_tenant_and_legitimate_company_switch():
    """Platform super admins retain cross-company access, and a company admin
    who belongs to a holding group can still switch into a group company
    (switch-company does its own accessible-company check)."""
    from app.domain.models import Group, GroupCompany, GroupMember

    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        home = _seed_company_with_admin(db, f"SW-HOME-{suffix}", perms=("admin:*",))
        other = _seed_company_with_admin(db, f"SW-OTH-{suffix}", perms=("admin:*",))
        platform = _seed_company_with_admin(db, f"SW-PLAT-{suffix}", perms=("super_admin:*",))
        outsider = _seed_company_with_admin(db, f"SW-OUT-{suffix}", perms=("admin:*",))
        group = Group(name=f"Holdings-{suffix}")
        db.add(group); db.flush()
        db.add_all([GroupCompany(group_id=group.id, company_id=home.id),
                    GroupCompany(group_id=group.id, company_id=other.id)])
        home_user = db.query(User).filter(User.company_id == home.id, User.username == "admin").one()
        db.add(GroupMember(group_id=group.id, user_id=home_user.id))
        db.add(Item(company_id=other.id, sku=f"SW-{suffix}", name="Other item"))
        db.commit()
        home_id, other_id, plat_id, out_id = home.id, other.id, platform.id, outsider.id

    # Platform super admin may read across tenants.
    h_plat = _auth(plat_id, "admin", "Admin@123456")
    r = client.get(f"/api/v1/items?company_id={other_id}", headers=h_plat)
    assert r.status_code == 200, r.text
    assert any(x["sku"] == f"SW-{suffix}" for x in r.json())

    # Group member company admin can switch into the other group company...
    h_home = _auth(home_id, "admin", "Admin@123456")
    r = client.post("/api/v1/auth/switch-company", json={"company_id": other_id}, headers=h_home)
    assert r.status_code == 200, r.text
    assert r.json()["company_id"] == other_id

    # ...switching revokes the previous company's session...
    assert client.get("/api/v1/me/companies", headers=h_home).status_code == 401

    # ...and the new company's token cannot switch outside accessible companies.
    h_switched = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = client.post("/api/v1/auth/switch-company", json={"company_id": out_id}, headers=h_switched)
    assert r.status_code == 403, r.text


def test_prometheus_metrics_scrapeable_without_user_auth():
    """Regression (2026-12-10 audit): Prometheus scrapes /metrics/prometheus
    with no user token (deployment/monitoring/prometheus.yml), but the
    authorization middleware required data:view, so the scrape always got
    401 and the peaops-api target was permanently down. Metrics expose only
    aggregate counters/version, and the production proxy never forwards
    /metrics externally, so the endpoint is public like /health."""
    r = client.get("/metrics/prometheus")
    assert r.status_code == 200, r.text
    assert "peaops_requests_total" in r.text

    # Public metrics must not widen API access.
    r = client.get("/api/v1/invoices?company_id=1")
    assert r.status_code == 401, r.text


def test_company_cannot_read_other_company_items():
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        a = Company(code=f"ISO-A-{suffix}", name="Isolation A", base_currency="INR")
        b = Company(code=f"ISO-B-{suffix}", name="Isolation B", base_currency="INR")
        db.add_all([a, b]); db.flush()
        role_a = Role(company_id=a.id, code="company_admin", name="Company Admin A", system_role=True)
        role_b = Role(company_id=b.id, code="company_admin", name="Company Admin B", system_role=True)
        db.add_all([role_a, role_b]); db.flush()
        db.add(RolePermission(role_id=role_a.id, permission="admin:*"))
        db.add(RolePermission(role_id=role_b.id, permission="data:view"))
        db.flush()
        user_a = User(company_id=a.id, username="admin", display_name="Admin A", password_hash=hash_password("Admin@123456"))
        user_b = User(company_id=b.id, username="admin", display_name="Admin B", password_hash=hash_password("Admin@123456"))
        db.add_all([user_a, user_b]); db.flush()
        db.add(UserRole(user_id=user_a.id, role_id=role_a.id))
        db.add(UserRole(user_id=user_b.id, role_id=role_b.id))
        db.add(Item(company_id=a.id, sku=f"ISO-{suffix}", name="Isolated item A"))
        db.commit()
        a_id, b_id = a.id, b.id

    _auth(a_id, "admin", "Admin@123456")
    hb = _auth(b_id, "admin", "Admin@123456")

    # B lists own company
    r = client.get(f"/api/v1/items?company_id={b_id}", headers=hb)
    assert r.status_code == 200
    assert not any(x["sku"] == f"ISO-{suffix}" for x in r.json())

    # B queries A's company -> 403
    r = client.get(f"/api/v1/items?company_id={a_id}", headers=hb)
    assert r.status_code == 403, r.text

    # B posts to A's company -> 403
    r = client.post("/api/v1/items", json={"company_id": a_id, "sku": f"BRESP-{suffix}", "name": "B sneak"}, headers=hb)
    assert r.status_code == 403
    with SessionLocal() as db:
        assert not db.query(Item).filter(Item.sku == f"BRESP-{suffix}").first()


def test_list_endpoints_exist_and_stay_tenant_scoped():
    """Regression (2026-12-10 audit, frontend P0-2): the web UI lists payments,
    journal entries, supplier quotes, inventory movements/policies/reservations,
    stock transfers, approvals and admin users/roles, but the backend only had
    POST handlers for them, so every View tab 405d. The new GET endpoints must
    exist, return the caller's company rows, and deny other companies."""
    from datetime import date as _date

    from app.domain.models import Invoice, Party, Payment

    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        owner = _seed_company_with_admin(db, f"LST-A-{suffix}", perms=("finance:payment", "data:view", "admin:users", "admin:roles"))
        attacker = _seed_company_with_admin(db, f"LST-B-{suffix}", perms=("admin:*",))
        party = Party(company_id=owner.id, party_type="customer", code=f"C-{suffix}", name="List party")
        db.add(party); db.flush()
        invoice = Invoice(company_id=owner.id, party_id=party.id, invoice_type="ar", number=f"INV-{suffix}",
                          invoice_date=_date(2026, 11, 1), due_date=_date(2026, 12, 1), total_amount=100, status="open")
        db.add(invoice); db.flush()
        payment = Payment(company_id=owner.id, party_id=party.id, payment_type="receipt",
                          reference=f"RCPT-{suffix}", payment_date=_date(2026, 11, 2), amount=100, unallocated_amount=100)
        db.add(payment); db.commit()
        owner_id, attacker_id, payment_id, invoice_id = owner.id, attacker.id, payment.id, invoice.id

    h_owner = _auth(owner_id, "admin", "Admin@123456")
    h_attacker = _auth(attacker_id, "admin", "Admin@123456")

    for path in ("payments", "journal-entries", "supplier-quotes", "inventory/movements",
                 "inventory/policies", "inventory/reservations", "stock-transfers", "approvals",
                 "admin/users", "admin/roles"):
        r = client.get(f"/api/v1/{path}?company_id={owner_id}", headers=h_owner)
        assert r.status_code == 200, (path, r.text)
        r = client.get(f"/api/v1/{path}?company_id={owner_id}", headers=h_attacker)
        assert r.status_code == 403, (path, r.text)

    # The seeded payment is visible in its own tenant's list.
    r = client.get(f"/api/v1/payments?company_id={owner_id}", headers=h_owner)
    assert any(x["id"] == payment_id for x in r.json())

    # Path-ID write across tenants: allocate another company's payment -> 403.
    r = client.post(f"/api/v1/payments/{payment_id}/allocate", json={"invoice_id": invoice_id, "amount": 10}, headers=h_attacker)
    assert r.status_code == 403, r.text
    with SessionLocal() as db:
        unchanged = db.get(Payment, payment_id)
        assert str(unchanged.unallocated_amount) in ("100", "100.00")


def test_platform_settings_and_provisioning_require_super_admin():
    """Regression (2026-12-10 audit, backend P0-3/P0-5): SMTP and SSO settings
    are platform-wide singletons, yet any tenant company admin (admin:*)
    satisfied the old admin:smtp check and could repoint platform mail/SSO.
    Tenant/company provisioning likewise only needed admin:* via the legacy
    admin:tenants/admin:company permissions. All now require super_admin:*."""
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        tenant_admin = _seed_company_with_admin(db, f"PLT-A-{suffix}", perms=("admin:*",))
        platform = _seed_company_with_admin(db, f"PLT-P-{suffix}", perms=("super_admin:*",))
        tenant_id, plat_id = tenant_admin.id, platform.id

    h_tenant = _auth(tenant_id, "admin", "Admin@123456")
    h_plat = _auth(plat_id, "admin", "Admin@123456")

    for path in ("/api/v1/admin/smtp-settings", "/api/v1/admin/sso-settings"):
        assert client.put(path, json={}, headers=h_tenant).status_code == 403
        assert client.put(path, json={}, headers=h_plat).status_code == 200

    # Bare company creation and legacy tenant provisioning are platform-only.
    r = client.post("/api/v1/companies", json={"code": f"BARE{suffix[:6]}", "name": "Bare", "base_currency": "INR"}, headers=h_tenant)
    assert r.status_code == 403, r.text

    # A company admin's company list is scoped to accessible companies only.
    r = client.get("/api/v1/companies", headers=h_tenant)
    assert r.status_code == 200, r.text
    assert all(c["id"] == tenant_id for c in r.json())


def test_path_id_and_foreign_key_tenant_sweep():
    """Regression (2026-12-10 audit, Phase 2B slice 1): legacy path-ID
    endpoints used ad-hoc exact-company checks (denying even platform
    super admins) and several creates never validated foreign IDs against
    the company (BOM item/component, maintenance asset, treasury/bank
    accounts, payment bank account, notification user). Cross-tenant
    references must 404, cross-tenant path writes 403, and platform super
    admins must be able to operate cross-tenant."""
    from datetime import date as _date

    from app.domain.models import (
        Account,
        BankAccount,
        BillOfMaterial,
        Item,
        MaintenanceAsset,
        Party,
        Project,
    )

    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        a = _seed_company_with_admin(db, f"SWEEP-A-{suffix}", perms=("admin:*",))
        b = _seed_company_with_admin(db, f"SWEEP-B-{suffix}", perms=("admin:*",))
        plat = _seed_company_with_admin(db, f"SWEEP-P-{suffix}", perms=("super_admin:*",))
        a_item = Item(company_id=a.id, sku=f"A-{suffix}", name="A item"); db.add(a_item)
        b_item = Item(company_id=b.id, sku=f"B-{suffix}", name="B item"); db.add(b_item); db.flush()
        bom = BillOfMaterial(company_id=a.id, item_id=a_item.id); db.add(bom)
        project = Project(company_id=a.id, code=f"P-{suffix}", name="A project", start_date=_date(2026, 11, 1)); db.add(project)
        asset = MaintenanceAsset(company_id=a.id, code=f"MA-{suffix}", name="A asset", purchase_date=_date(2026, 1, 1)); db.add(asset)
        gl = Account(company_id=a.id, code=f"GL{suffix[:8]}", name="A GL", account_type="asset"); db.add(gl); db.flush()
        bank = BankAccount(company_id=a.id, code=f"BK{suffix[:8]}", name="A bank", gl_account_id=gl.id); db.add(bank)
        b_party = Party(company_id=b.id, party_type="customer", code=f"BP-{suffix}", name="B party"); db.add(b_party); db.flush()
        a_admin = db.query(User).filter(User.company_id == a.id, User.username == "admin").one()
        db.commit()
        a_id, b_id, plat_id = a.id, b.id, plat.id
        a_item_id, b_item_id, bom_id, project_id = a_item.id, b_item.id, bom.id, project.id
        asset_id, gl_id, bank_id, b_party_id, a_admin_id = asset.id, gl.id, bank.id, b_party.id, a_admin.id

    h_b = _auth(b_id, "admin", "Admin@123456")
    h_a = _auth(a_id, "admin", "Admin@123456")
    h_plat = _auth(plat_id, "admin", "Admin@123456")

    # BOM create with another tenant's item -> 404
    r = client.post("/api/v1/bill-of-materials", json={"company_id": b_id, "item_id": a_item_id, "revision": 1}, headers=h_b)
    assert r.status_code == 404, r.text
    # BOM line on foreign BOM -> 403
    r = client.post(f"/api/v1/bill-of-materials/{bom_id}/lines", json={"bom_id": bom_id, "component_id": b_item_id, "quantity": 1}, headers=h_b)
    assert r.status_code == 403, r.text
    # BOM line with foreign component -> 404
    r = client.post(f"/api/v1/bill-of-materials/{bom_id}/lines", json={"bom_id": bom_id, "component_id": b_item_id, "quantity": 1}, headers=h_a)
    assert r.status_code == 404, r.text
    # Platform super admin may add a line to any tenant's BOM (own-company component).
    r = client.post(f"/api/v1/bill-of-materials/{bom_id}/lines", json={"bom_id": bom_id, "component_id": a_item_id, "quantity": 1}, headers=h_plat)
    assert r.status_code == 200, r.text

    # Project task on foreign project -> 403
    r = client.post(f"/api/v1/projects/{project_id}/tasks", json={"project_id": project_id, "name": "x"}, headers=h_b)
    assert r.status_code == 403, r.text

    # Maintenance work order with foreign asset -> 404
    r = client.post("/api/v1/maintenance-work-orders", json={"company_id": b_id, "number": f"MW-{suffix}", "asset_id": asset_id}, headers=h_b)
    assert r.status_code == 404, r.text

    # Treasury account with foreign bank account -> 404
    r = client.post("/api/v1/treasury-accounts", json={"company_id": b_id, "code": f"T-{suffix}", "name": "T", "bank_account_id": bank_id}, headers=h_b)
    assert r.status_code == 404, r.text

    # Bank account with foreign GL account -> 404
    r = client.post("/api/v1/bank-accounts", json={"company_id": b_id, "code": f"BA{suffix[:8]}", "name": "BA", "gl_account_id": gl_id}, headers=h_b)
    assert r.status_code == 404, r.text

    # Payment with foreign bank account -> 404
    r = client.post("/api/v1/payments", json={
        "company_id": b_id, "party_id": b_party_id, "bank_account_id": bank_id,
        "payment_type": "receipt", "reference": f"RCPT-{suffix}", "payment_date": "2026-11-18", "amount": "10",
    }, headers=h_b)
    assert r.status_code == 404, r.text

    # Bank reconciliation with foreign bank account -> 404
    r = client.post(f"/api/v1/bank-reconciliations?company_id={b_id}&bank_account_id={bank_id}&statement_date=2026-11-30&opening_balance=0&closing_balance=0", headers=h_b)
    assert r.status_code == 404, r.text

    # Notification addressed to another tenant's user -> 404
    r = client.post(f"/api/v1/notifications?company_id={b_id}&title=Hi&user_id={a_admin_id}", headers=h_b)
    assert r.status_code == 404, r.text