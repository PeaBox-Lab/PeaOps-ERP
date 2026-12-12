"""Payroll statutory exports: run summary and employee register."""
import uuid
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import Company, Role, RolePermission, User, UserRole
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
        db.commit()
        return company.id, suffix


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _payroll_run(company_id, suffix, headers):
    employee = client.post("/api/v1/hr/employees", json={
        "company_id": company_id, "employee_code": f"EMP-{suffix}", "first_name": "Ravi",
        "last_name": "Kumar", "joining_date": TODAY, "pan": "ABCDE1234F", "uan": "100000000001",
        "pf_applicable": True, "esi_applicable": True,
    }, headers=headers)
    assert employee.status_code == 200, employee.text
    structure = client.post("/api/v1/hr/salary-structures", json={
        "company_id": company_id, "employee_id": employee.json()["id"], "effective_from": TODAY,
        "basic": "20000", "hra": "5000", "conveyance": "1000", "special_allowance": "4000",
        "pf_applicable": True, "esi_applicable": True, "income_tax": "1000",
    }, headers=headers)
    assert structure.status_code == 200, structure.text
    run = client.post("/api/v1/payroll/runs", json={
        "company_id": company_id, "period_start": "2026-11-01", "period_end": "2026-11-30",
    }, headers=headers)
    assert run.status_code == 200, run.text
    return run.json()["id"]


def test_statutory_summary_and_register():
    company_id, suffix = _seed("STAT")
    headers = _auth(company_id)
    run_id = _payroll_run(company_id, suffix, headers)

    summary = client.get(f"/api/v1/payroll/runs/{run_id}/statutory-summary", headers=headers)
    assert summary.status_code == 200, summary.text
    data = summary.json()
    assert data["run_id"] == run_id
    assert data["employee_count"] == 1
    assert Decimal(data["totals"]["gross"]) == Decimal("30000.00")
    assert Decimal(data["totals"]["pf_employee"]) == Decimal("1800.00")
    assert Decimal(data["totals"]["pf_employer"]) == Decimal("1800.00")
    assert Decimal(data["totals"]["professional_tax"]) == Decimal("200.00")
    assert Decimal(data["totals"]["income_tax"]) == Decimal("1000.00")
    assert Decimal(data["totals"]["total_deductions"]) == Decimal("3000.00")
    assert Decimal(data["totals"]["net_pay"]) == Decimal("27000.00")

    register = client.get(f"/api/v1/payroll/runs/{run_id}/statutory-register", headers=headers)
    assert register.status_code == 200, register.text
    rows = register.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["employee_code"] == f"EMP-{suffix}"
    assert row["uan"] == "100000000001"
    assert row["pan"] == "ABCDE1234F"
    assert Decimal(row["gross"]) == Decimal("30000.00")
    assert Decimal(row["net_pay"]) == Decimal("27000.00")


def test_statutory_exports_tenant_isolation():
    company_id, suffix = _seed("STATX")
    other_id, _ = _seed("STATY")
    headers, other_headers = _auth(company_id), _auth(other_id)
    run_id = _payroll_run(company_id, suffix, headers)

    assert client.get(f"/api/v1/payroll/runs/{run_id}/statutory-summary", headers=other_headers).status_code == 403
    assert client.get(f"/api/v1/payroll/runs/{run_id}/statutory-register", headers=other_headers).status_code == 403
    assert client.get("/api/v1/payroll/runs/999999/statutory-summary", headers=headers).status_code == 404
