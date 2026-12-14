"""Service-desk knowledge base + CSAT feedback."""
import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import Company, KnowledgeArticle, NumberSequence, Role, RolePermission, ServiceTicket, User, UserRole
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
        db.add(NumberSequence(company_id=company.id, document_type="service_ticket", prefix="TKT", next_number=1))
        db.commit()
        return company.id


def _auth(company_id: int, username: str = "admin"):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _viewer(company_id: int):
    suffix = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        role = Role(company_id=company_id, code=f"viewer-{suffix}", name="Viewer", system_role=True)
        db.add(role); db.flush()
        db.add(RolePermission(role_id=role.id, permission="data:view"))
        user = User(company_id=company_id, username=f"viewer-{suffix}", display_name="Viewer",
                    password_hash=hash_password(PASSWORD))
        db.add(user); db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
    return _auth(company_id, f"viewer-{suffix}")


def _resolved_ticket(company_id: int, headers, subject="Printer jam"):
    r = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": subject, "description": "details"}, headers=headers)
    assert r.status_code == 200, r.text
    tid = r.json()["id"]
    r = client.patch(f"/api/v1/service/tickets/{tid}", json={"status": "resolved"}, headers=headers)
    assert r.status_code == 200, r.text
    return tid


def test_kb_publish_list_detail_and_view_count():
    company_id = _seed("KB")
    headers = _auth(company_id)
    pub = client.post("/api/v1/service/kb/articles", json={
        "company_id": company_id, "title": "Reset your password", "body": "Use Settings > Security.",
        "category": "account", "status": "published"}, headers=headers)
    assert pub.status_code == 200, pub.text
    draft = client.post("/api/v1/service/kb/articles", json={
        "company_id": company_id, "title": "Secret draft", "body": "not ready"}, headers=headers)
    assert draft.status_code == 200, draft.text

    viewer = _viewer(company_id)
    listed = client.get(f"/api/v1/service/kb/articles?company_id={company_id}", headers=viewer)
    assert [a["title"] for a in listed.json()] == ["Reset your password"]
    # Viewer cannot list drafts or read the draft directly.
    assert client.get(f"/api/v1/service/kb/articles?company_id={company_id}&status=draft", headers=viewer).status_code == 403
    assert client.get(f"/api/v1/service/kb/articles/{draft.json()['id']}", headers=viewer).status_code == 404
    # Detail reads increment the view counter.
    aid = pub.json()["id"]
    first = client.get(f"/api/v1/service/kb/articles/{aid}", headers=viewer).json()
    second = client.get(f"/api/v1/service/kb/articles/{aid}", headers=viewer).json()
    assert first["view_count"] == 1 and second["view_count"] == 2
    # Search filter.
    found = client.get(f"/api/v1/service/kb/articles?company_id={company_id}&q=security", headers=viewer)
    assert [a["id"] for a in found.json()] == [aid]


def test_kb_patch_delete_and_cross_company():
    company_id = _seed("KB2")
    other_id = _seed("KB3")
    headers = _auth(company_id)
    created = client.post("/api/v1/service/kb/articles", json={
        "company_id": company_id, "title": "Old title", "body": "body"}, headers=headers).json()
    patched = client.patch(f"/api/v1/service/kb/articles/{created['id']}",
                           json={"title": "New title", "status": "published"}, headers=headers)
    assert patched.status_code == 200 and patched.json()["title"] == "New title"
    cross = client.get(f"/api/v1/service/kb/articles/{created['id']}", headers=_auth(other_id))
    assert cross.status_code == 403
    deleted = client.delete(f"/api/v1/service/kb/articles/{created['id']}", headers=headers)
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert client.get(f"/api/v1/service/kb/articles/{created['id']}", headers=headers).status_code == 404


def test_csat_feedback_lifecycle_and_summary():
    company_id = _seed("CSAT")
    headers = _auth(company_id)
    open_r = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": "Still open"}, headers=headers)
    open_id = open_r.json()["id"]
    # Feedback on an unresolved ticket is rejected.
    early = client.post(f"/api/v1/service/tickets/{open_id}/feedback", json={"rating": 5}, headers=headers)
    assert early.status_code == 409, early.text

    t1 = _resolved_ticket(company_id, headers, "Ticket one")
    t2 = _resolved_ticket(company_id, headers, "Ticket two")
    fb1 = client.post(f"/api/v1/service/tickets/{t1}/feedback", json={"rating": 5, "comment": "Great"}, headers=headers)
    assert fb1.status_code == 200 and fb1.json()["rating"] == 5
    fb2 = client.post(f"/api/v1/service/tickets/{t2}/feedback", json={"rating": 3}, headers=headers)
    assert fb2.status_code == 200
    # Re-submit replaces (one feedback per ticket).
    again = client.post(f"/api/v1/service/tickets/{t1}/feedback", json={"rating": 4, "comment": "Revised"}, headers=headers)
    assert again.json()["id"] == fb1.json()["id"] and again.json()["rating"] == 4
    assert client.get(f"/api/v1/service/tickets/{t1}/feedback", headers=headers).json()["rating"] == 4
    assert client.get(f"/api/v1/service/tickets/{open_id}/feedback", headers=headers).status_code == 404

    summary = client.get(f"/api/v1/service/csat-summary?company_id={company_id}", headers=headers)
    assert summary.status_code == 200, summary.text
    data = summary.json()
    assert data["response_count"] == 2
    assert data["average_rating"] == 3.5
    assert data["distribution"]["4"] == 1 and data["distribution"]["3"] == 1
    assert data["finished_ticket_count"] == 2 and data["response_rate_pct"] == 100.0
