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


def test_create_opportunity_persists_stage_and_probability():
    """Regression (2026-12-10 audit): create_opportunity passed stage= and
    probability= to a model without those columns, so the API 500d and the
    values were lost. They must persist and round-trip."""
    company_id, _ = _seed("CRM-OPP1", ("admin:*", "sales:write"))
    headers = _auth(company_id)

    resp = client.post(f"/api/v1/opportunities?company_id={company_id}&title=Big+deal&amount=1500000&stage=proposal&probability=50", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["stage"] == "proposal"
    assert data["probability"] == 50

    listed = client.get(f"/api/v1/opportunities?company_id={company_id}", headers=headers)
    assert listed.status_code == 200, listed.text
    assert any(o["id"] == data["id"] and o["stage"] == "proposal" and o["probability"] == 50 for o in listed.json())


def test_create_opportunity_resolves_pipeline_stage_defaults():
    company_id, _ = _seed("CRM-OPP2", ("admin:*", "sales:write"))
    headers = _auth(company_id)

    stage = client.post(f"/api/v1/pipeline-stages?company_id={company_id}&code=negotiation&name=Negotiation&sort_order=4&default_probability=75", headers=headers)
    assert stage.status_code == 200, stage.text

    resp = client.post(f"/api/v1/opportunities?company_id={company_id}&title=Derived&amount=100&pipeline_stage_id={stage.json()['id']}", headers=headers)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["pipeline_stage_id"] == stage.json()["id"]
    assert data["stage"] == "negotiation"
    assert data["probability"] == 75


def test_update_opportunity_stage_and_tenant_scope():
    company_id, _ = _seed("CRM-OPP3", ("admin:*", "sales:write"))
    other_id, _ = _seed("CRM-OPP3B", ("admin:*", "sales:write"))
    headers = _auth(company_id)
    other_headers = _auth(other_id)

    created = client.post(f"/api/v1/opportunities?company_id={company_id}&title=Move+me&amount=500&stage=prospecting&probability=10", headers=headers)
    assert created.status_code == 200, created.text
    opp_id = created.json()["id"]

    updated = client.patch(f"/api/v1/opportunities/{opp_id}?stage=qualified&probability=25", headers=headers)
    assert updated.status_code == 200, updated.text
    assert updated.json()["stage"] == "qualified"
    assert updated.json()["probability"] == 25

    # Cross-tenant progression is denied.
    assert client.patch(f"/api/v1/opportunities/{opp_id}?stage=won&probability=100", headers=other_headers).status_code == 403

    # A pipeline stage from another company cannot be attached.
    foreign_stage = client.post(f"/api/v1/pipeline-stages?company_id={other_id}&code=foreign&name=Foreign&sort_order=1&default_probability=10", headers=other_headers)
    assert foreign_stage.status_code == 200, foreign_stage.text
    resp = client.patch(f"/api/v1/opportunities/{opp_id}?pipeline_stage_id={foreign_stage.json()['id']}", headers=headers)
    assert resp.status_code == 404, resp.text


def test_provision_company_seeds_default_pipeline_stages():
    import uuid as _uuid
    super_id, _ = _seed("CRM-PROV", ("super_admin:*",))
    headers = _auth(super_id)
    code = f"NEWCO{_uuid.uuid4().hex[:5].upper()}"

    provisioned = client.post("/api/v1/admin/companies/provision", json={
        "code": code, "name": "New prosperity Ltd", "base_currency": "INR",
        "admin_username": "admin", "admin_display_name": "Company Administrator",
    }, headers=headers)
    assert provisioned.status_code == 200, provisioned.text
    new_company = provisioned.json()["id"]
    new_password = provisioned.json()["admin_password"]

    login = client.post("/api/v1/auth/login", json={
        "company_id": new_company, "username": "admin", "password": new_password})
    assert login.status_code == 200, login.text
    h_new = {"Authorization": f"Bearer {login.json()['access_token']}"}
    stages = client.get(f"/api/v1/pipeline-stages?company_id={new_company}", headers=h_new)
    assert stages.status_code == 200, stages.text
    codes = {s["code"] for s in stages.json()}
    assert {"prospecting", "qualified", "proposal", "negotiation", "won", "lost"} <= codes


def test_lead_conversion_creates_party_idempotently():
    company_id, _ = _seed("CRM-CONV", ("admin:*", "sales:write"))
    other_id, _ = _seed("CRM-CONVB", ("admin:*", "sales:write"))
    headers = _auth(company_id)
    other_headers = _auth(other_id)

    lead = client.post(f"/api/v1/leads?company_id={company_id}&name=Priya+Sharma&email=priya%40example.com&source=referral", headers=headers)
    assert lead.status_code == 200, lead.text
    lead_id = lead.json()["id"]

    converted = client.post(f"/api/v1/leads/{lead_id}/convert?party_type=customer", headers=headers)
    assert converted.status_code == 200, converted.text
    party = converted.json()
    assert party["name"] == "Priya Sharma"
    assert party["party_type"] == "customer"
    assert party["already_converted"] is False

    again = client.post(f"/api/v1/leads/{lead_id}/convert?party_type=customer", headers=headers)
    assert again.status_code == 200, again.text
    assert again.json()["id"] == party["id"]
    assert again.json()["already_converted"] is True

    # Another tenant's admin cannot convert this lead.
    assert client.post(f"/api/v1/leads/{lead_id}/convert?party_type=customer", headers=other_headers).status_code == 403