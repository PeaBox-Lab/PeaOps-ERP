"""Bulk-import accepts both the raw CSV string (legacy) and a JSON object body."""
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import SessionLocal
from app.domain.models import Company, Item, Role, RolePermission, User, UserRole
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"


def _seed_superadmin(prefix: str):
    suffix = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        company = Company(code=f"{prefix}-{suffix}", name=f"{prefix} {suffix}", base_currency="INR")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="super", name="Super", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="super_admin:*"))
        user = User(company_id=company.id, username="root", display_name="Root",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        return company.id


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "root",
                                                "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_bulk_import_accepts_json_object_body():
    company_id = _seed_superadmin("BIMPORT")
    sku = f"SKU-{uuid.uuid4().hex[:6].upper()}"
    r = client.post("/api/v1/admin/bulk-import",
                    params={"company_id": company_id, "entity": "items"},
                    json={"entity": "items", "csv_text": f"sku,name,unit\n{sku},Imported Widget,EA\n"},
                    headers=_auth(company_id))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_rows"] == 1
    assert len(body["imported"]) == 1
    with SessionLocal() as db:
        assert db.scalar(select(Item).where(Item.company_id == company_id, Item.sku == sku)) is not None


def test_bulk_import_still_accepts_raw_string_body():
    company_id = _seed_superadmin("BIMPORTR")
    sku = f"SKU-{uuid.uuid4().hex[:6].upper()}"
    r = client.post("/api/v1/admin/bulk-import",
                    params={"company_id": company_id, "entity": "items"},
                    json=f"sku,name,unit\n{sku},Raw Widget,EA\n",
                    headers=_auth(company_id))
    assert r.status_code == 200, r.text
    assert len(r.json()["imported"]) == 1
