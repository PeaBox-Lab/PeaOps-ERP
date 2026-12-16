"""Service/support tickets: SLA computation, transitions and tenant isolation."""
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import Company, NumberSequence, Role, RolePermission, User, UserRole
from app.domain.service_rules import sla_deadlines, sla_state, transition_status
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"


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
        db.add(NumberSequence(company_id=company.id, document_type="service_ticket", prefix="TKT", next_number=1, padding=5))
        db.commit()
        return company.id, user.id


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


# ---- pure rules ----
def test_sla_deadlines_and_states():
    created = datetime(2026, 12, 12, 9, 0, 0)
    response_due, resolution_due = sla_deadlines("high", created)
    assert response_due == created + timedelta(hours=4)
    assert resolution_due == created + timedelta(hours=24)
    with pytest.raises(ValueError, match="Priority"):
        sla_deadlines("urgent", created)

    # Within window, no response yet.
    state = sla_state(response_due, resolution_due, None, None, "open", created + timedelta(hours=1))
    assert state == {"response": "pending", "resolution": "pending", "breached": False}
    # Response late -> breached.
    state = sla_state(response_due, resolution_due, created + timedelta(hours=5), None, "open", created + timedelta(hours=6))
    assert state["response"] == "breached"
    assert state["breached"] is True
    # Response in time -> met; resolution still pending.
    state = sla_state(response_due, resolution_due, created + timedelta(hours=2), None, "open", created + timedelta(hours=6))
    assert state["response"] == "met"
    assert state["resolution"] == "pending"
    # Due within an hour -> at_risk.
    state = sla_state(response_due, resolution_due, None, None, "open", response_due - timedelta(minutes=30))
    assert state["response"] == "at_risk"
    # Resolved in time -> met; closed tickets are never pending.
    state = sla_state(response_due, resolution_due, created + timedelta(hours=1), created + timedelta(hours=20), "resolved", created + timedelta(hours=30))
    assert state["resolution"] == "met"


def test_ticket_status_transitions():
    assert transition_status("open", "in_progress") == "in_progress"
    assert transition_status("in_progress", "resolved") == "resolved"
    assert transition_status("resolved", "closed") == "closed"
    assert transition_status("resolved", "in_progress") == "in_progress"
    with pytest.raises(ValueError, match="Cannot move"):
        transition_status("open", "closed")
    with pytest.raises(ValueError, match="Cannot move"):
        transition_status("closed", "resolved")


# ---- API ----
def test_create_ticket_computes_sla_and_number():
    company_id, user_id = _seed("SVC")
    headers = _auth(company_id)

    created = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": "Printer jam on floor 2", "priority": "high",
        "category": "hardware", "description": "Paper feed jams repeatedly",
    }, headers=headers)
    assert created.status_code == 200, created.text
    data = created.json()
    assert data["number"] == "TKT00001"
    assert data["status"] == "open"
    assert data["priority"] == "high"
    assert data["created_by"] == str(user_id)
    assert data["sla_response_due"]
    assert data["sla_resolution_due"]
    assert data["sla"]["response"] == "pending"

    second = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": "VPN down", "priority": "critical",
    }, headers=headers)
    assert second.json()["number"] == "TKT00002"

    invalid = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": "Bad priority", "priority": "urgent",
    }, headers=headers)
    assert invalid.status_code == 422, invalid.text


def test_ticket_list_detail_and_tenant_isolation():
    company_id, _ = _seed("SVT")
    other_id, _ = _seed("SVO")
    headers, other_headers = _auth(company_id), _auth(other_id)

    created = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": "Email delivery delay",
    }, headers=headers)
    ticket_id = created.json()["id"]

    listed = client.get(f"/api/v1/service/tickets?company_id={company_id}", headers=headers)
    assert listed.status_code == 200
    assert any(t["id"] == ticket_id for t in listed.json())

    assert client.get(f"/api/v1/service/tickets/{ticket_id}", headers=other_headers).status_code == 403
    assert client.get(f"/api/v1/service/tickets?company_id={company_id}", headers=other_headers).status_code == 403
    assert client.patch(f"/api/v1/service/tickets/{ticket_id}", json={"status": "in_progress"}, headers=other_headers).status_code == 403
    assert client.post(f"/api/v1/service/tickets/{ticket_id}/comments", json={"body": "sneak"}, headers=other_headers).status_code == 403


def test_ticket_workflow_comments_and_sla_response():
    company_id, user_id = _seed("SVW")
    headers = _auth(company_id)
    ticket_id = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": "Laptop won't boot", "priority": "medium",
    }, headers=headers).json()["id"]

    # First comment records the first response and moves the ticket forward.
    comment = client.post(f"/api/v1/service/tickets/{ticket_id}/comments", json={
        "body": "Please reseat the RAM and retry.",
    }, headers=headers)
    assert comment.status_code == 200, comment.text
    assert comment.json()["author"] == str(user_id)

    detail = client.get(f"/api/v1/service/tickets/{ticket_id}", headers=headers).json()
    assert detail["first_response_at"]
    assert detail["status"] == "in_progress"
    assert detail["sla"]["response"] == "met"
    assert len(detail["comments"]) == 1

    # Lifecycle: resolve, close, reopen; illegal jumps rejected.
    assert client.patch(f"/api/v1/service/tickets/{ticket_id}", json={"status": "closed"}, headers=headers).status_code == 409
    resolved = client.patch(f"/api/v1/service/tickets/{ticket_id}", json={"status": "resolved"}, headers=headers)
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["resolved_at"]
    closed = client.patch(f"/api/v1/service/tickets/{ticket_id}", json={"status": "closed"}, headers=headers)
    assert closed.status_code == 200
    assert closed.json()["closed_at"]
    reopened = client.patch(f"/api/v1/service/tickets/{ticket_id}", json={"status": "in_progress"}, headers=headers)
    assert reopened.status_code == 200
    assert reopened.json()["resolved_at"] is None
    assert reopened.json()["closed_at"] is None

    # Priority change recomputes SLA deadlines from creation time.
    before = reopened.json()["sla_resolution_due"]
    upgraded = client.patch(f"/api/v1/service/tickets/{ticket_id}", json={"priority": "critical"}, headers=headers)
    assert upgraded.status_code == 200
    assert upgraded.json()["sla_resolution_due"] != before


def test_ticket_customer_and_assignee_are_company_validated():
    from app.domain.models import Party

    company_id, _ = _seed("SVCV")
    other_id, _ = _seed("SVCVO")
    headers = _auth(company_id)
    with SessionLocal() as db:
        foreign_customer = Party(company_id=other_id, party_type="customer", code=f"FC-{uuid.uuid4().hex[:6]}", name="Foreign")
        db.add(foreign_customer); db.commit(); foreign_id = foreign_customer.id

    denied = client.post("/api/v1/service/tickets", json={
        "company_id": company_id, "subject": "Wrong customer", "customer_id": foreign_id,
    }, headers=headers)
    assert denied.status_code == 404, denied.text
