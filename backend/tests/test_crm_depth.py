"""CRM depth: pipeline stages and tasks acceptance coverage."""
import pytest
from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import PipelineStage, Task, Company, Role, RolePermission, User, UserRole
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"

def _seed(company_code: str, permissions: tuple[str, ...] = ("admin:*",)):
    with SessionLocal() as db:
        company = Company(code=company_code, name=company_code, base_currency="INR")
        db.add(company); db.flush()
        role = Role(company_id=company.id, code="crm_user", name="CRM user", system_role=True)
        db.add(role); db.flush()
        for permission in permissions:
            db.add(RolePermission(role_id=role.id, permission=permission))
            db.flush()
        user = User(company_id=company.id, username="crmuser", display_name="CRM User",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.flush()
        db.commit()
        return company.id, user.id

def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "crmuser", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}

def _params(**kwargs):
    return "&".join(f"{k}={v}" for k, v in kwargs.items())

def test_create_pipeline_stage():
    company_id, _ = _seed("CRM-CPS", ("admin:*", "sales:write"))
    headers = _auth(company_id)

    resp = client.post(f"/api/v1/pipeline-stages?company_id={company_id}&code=demo&name=Demo+Stage&sort_order=4&default_probability=75", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["code"] == "demo"
    assert data["name"] == "Demo Stage"
    assert data["sort_order"] == 4
    assert data["default_probability"] == 75

def test_list_pipeline_stages():
    company_id, _ = _seed("CRM-PS", ("admin:*", "sales:write"))
    headers = _auth(company_id)
    with SessionLocal() as db:
        for code, name, order, prob in [("prospecting", "Prospecting", 1, 10), ("qualified", "Qualified", 2, 25)]:
            db.add(PipelineStage(company_id=company_id, code=code, name=name, sort_order=order, default_probability=prob))
        db.commit()

    resp = client.get(f"/api/v1/pipeline-stages?company_id={company_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    stages = resp.json()
    assert len(stages) >= 2

def test_create_task():
    company_id, _ = _seed("CRM-TASK", ("admin:*", "sales:write"))
    headers = _auth(company_id)

    resp = client.post(f"/api/v1/tasks?company_id={company_id}&title=Follow+up&description=Follow+up+on+proposal&due_date=2026-12-01&estimated_hours=2&status=open&assigned_to=admin", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["title"] == "Follow up"
    assert data["status"] == "open"
    assert data["assigned_to"] == "admin"

def test_task_requires_company_scope():
    company_a, _ = _seed("CRM-A", ("data:write", "sales:write"))
    company_b, _ = _seed("CRM-B", ("data:write", "sales:write"))
    headers_a = _auth(company_a)

    # Task created in company A
    resp = client.post(f"/api/v1/tasks?company_id={company_a}&title=Task+A", headers=headers_a)
    assert resp.status_code == 200

    # Same headers cannot create in company B
    resp_b = client.post(f"/api/v1/tasks?company_id={company_b}&title=Task+B", headers=headers_a)
    assert resp_b.status_code == 403, resp_b.text

def test_list_tasks_and_foreign_lead_rejected():
    company_id, _ = _seed("CRM-LIST", ("data:write", "data:view", "sales:write"))
    other_id, _ = _seed("CRM-LIST-OTH", ("data:write", "data:view", "sales:write"))
    headers = _auth(company_id)

    resp = client.post(f"/api/v1/tasks?company_id={company_id}&title=Listed+task", headers=headers)
    assert resp.status_code == 200, resp.text

    resp = client.get(f"/api/v1/tasks?company_id={company_id}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert any(t["title"] == "Listed task" for t in resp.json())

    # A lead from another company cannot be attached to a task here.
    with SessionLocal() as db:
        from app.domain.models import Lead
        foreign_lead = Lead(company_id=other_id, name="Foreign lead")
        db.add(foreign_lead); db.commit()
        foreign_lead_id = foreign_lead.id

    resp = client.post(f"/api/v1/tasks?company_id={company_id}&title=Bad+link&lead_id={foreign_lead_id}", headers=headers)
    assert resp.status_code == 404, resp.text