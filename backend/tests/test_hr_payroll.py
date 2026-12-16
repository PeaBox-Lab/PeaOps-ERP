"""HR/payroll math, tenant isolation and project timesheet coverage."""
import uuid
from datetime import date
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.core.db import SessionLocal
from app.domain.models import Company, Role, RolePermission, User, UserRole
from app.domain.payroll_rules import calculate_payslip
from app.main import app
from app.security.rules import hash_password

client = TestClient(app)
PASSWORD = "Admin@123456"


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


def _auth(company_id: int):
    r = client.post("/api/v1/auth/login", json={"company_id": company_id, "username": "admin",
                                                "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_payroll_math_is_deterministic_and_statutory():
    structure = SimpleNamespace(basic="20000", hra="5000", conveyance="1000",
                                special_allowance="4000", other_allowances="0",
                                pf_applicable=True, esi_applicable=True,
                                professional_tax="0", income_tax="1000")
    employee = SimpleNamespace(pf_applicable=True, esi_applicable=True)
    calc = calculate_payslip(structure, employee)

    assert calc["gross"] == 30000
    assert calc["pf_employee"] == 1800
    assert calc["pf_employer"] == 1800
    assert calc["esi_employee"] == 0
    assert calc["esi_employer"] == 0
    assert calc["professional_tax"] == 200
    assert calc["income_tax"] == 1000
    assert calc["total_deductions"] == 3000
    assert calc["net_pay"] == 27000

    low_income = SimpleNamespace(basic="12000", hra="3000", conveyance="500",
                                 special_allowance="0", other_allowances="0",
                                 pf_applicable=True, esi_applicable=True,
                                 professional_tax="0", income_tax="0")
    low = calculate_payslip(low_income)
    assert low["gross"] == 15500
    assert low["pf_employee"] == 1440
    assert low["esi_employee"] == 116.25
    assert low["esi_employer"] == 271.25
    assert low["professional_tax"] == 0
    assert low["net_pay"] == 13943.75


def test_hr_writes_are_tenant_scoped():
    a_id, suffix_a = _seed_company("HRA")
    b_id, _ = _seed_company("HRB")
    ha, hb = _auth(a_id), _auth(b_id)

    employee = client.post("/api/v1/hr/employees", json={
        "company_id": a_id, "employee_code": f"EMP-{suffix_a}", "first_name": "Asha",
        "joining_date": str(date.today()), "pan": "ABCDE1234F", "uan": "100000000001",
        "pf_applicable": True, "esi_applicable": True,
    }, headers=ha)
    assert employee.status_code == 200, employee.text
    employee_id = employee.json()["id"]

    balance = client.post("/api/v1/hr/leave-balances", json={
        "company_id": a_id, "employee_id": employee_id, "leave_type": "casual",
        "year": date.today().year, "opening_balance": 12,
    }, headers=ha)
    assert balance.status_code == 200, balance.text

    leave = client.post("/api/v1/hr/leave-requests", json={
        "company_id": a_id, "employee_id": employee_id, "leave_type": "casual",
        "from_date": "2026-12-01", "to_date": "2026-12-02", "reason": "Personal",
    }, headers=ha)
    assert leave.status_code == 200, leave.text

    assert client.get(f"/api/v1/hr/employees?company_id={a_id}", headers=hb).status_code == 403
    assert client.patch(f"/api/v1/hr/employees/{employee_id}", json={"first_name": "Intruder"},
                        headers=hb).status_code == 403
    assert client.post(f"/api/v1/hr/leave-requests/{leave.json()['id']}/approve",
                       json={"approved": True, "decided_by": "intruder"}, headers=hb).status_code == 403

    approve = client.post(f"/api/v1/hr/leave-requests/{leave.json()['id']}/approve",
                          json={"approved": True, "decided_by": "manager"}, headers=ha)
    assert approve.status_code == 200, approve.text
    remaining = client.get(f"/api/v1/hr/leave-balances?company_id={a_id}", headers=ha).json()
    assert any(b["balance"] == 10 for b in remaining)


def test_payroll_generation_and_project_profitability():
    company_id, suffix = _seed_company("PAY")
    headers = _auth(company_id)
    employee = client.post("/api/v1/hr/employees", json={
        "company_id": company_id, "employee_code": f"PAY-{suffix}", "first_name": "Ravi",
        "joining_date": str(date.today()),
    }, headers=headers).json()
    structure = client.post("/api/v1/hr/salary-structures", json={
        "company_id": company_id, "employee_id": employee["id"], "effective_from": str(date.today()),
        "basic": "20000", "hra": "5000", "conveyance": "1000", "special_allowance": "4000",
        "pf_applicable": True, "esi_applicable": True, "income_tax": "1000",
    }, headers=headers)
    assert structure.status_code == 200, structure.text

    run = client.post("/api/v1/payroll/runs", json={
        "company_id": company_id, "period_start": "2026-11-01", "period_end": "2026-11-30",
    }, headers=headers)
    assert run.status_code == 200, run.text
    assert run.json()["employee_count"] == 1
    assert float(run.json()["total_net"]) == 27000

    slips = client.get(f"/api/v1/payroll/runs/{run.json()['id']}/payslips", headers=headers)
    assert slips.status_code == 200
    assert len(slips.json()) == 1
    company_slips = client.get(f"/api/v1/payroll/payslips?company_id={company_id}&run_id={run.json()['id']}", headers=headers)
    assert company_slips.status_code == 200
    assert len(company_slips.json()) == 1
    detail = client.get(f"/api/v1/payroll/payslips/{slips.json()[0]['id']}", headers=headers)
    assert detail.status_code == 200
    assert float(detail.json()["components"]["pf_employee"]) == 1800

    project = client.post("/api/v1/projects", json={
        "company_id": company_id, "code": f"PRJ-{suffix}", "name": "Billable project",
        "start_date": str(date.today()),
    }, headers=headers).json()
    entry = client.post(f"/api/v1/projects/{project['id']}/time-entries", json={
        "company_id": company_id, "project_id": project["id"], "employee_id": employee["id"],
        "work_date": "2026-11-18", "hours": 8, "description": "Build payroll",
        "billable": True, "hourly_rate": "1500", "hourly_cost": "600",
    }, headers=headers)
    assert entry.status_code == 200, entry.text
    assert float(entry.json()["amount"]) == 12000
    time_entries = client.get(f"/api/v1/hr/time-entries?company_id={company_id}&project_id={project['id']}", headers=headers)
    assert time_entries.status_code == 200
    assert len(time_entries.json()) == 1

    profit = client.get(f"/api/v1/projects/{project['id']}/profitability", headers=headers)
    assert profit.status_code == 200, profit.text
    assert float(profit.json()["revenue"]) == 12000
    assert float(profit.json()["margin"]) == 7200


def test_approver_attribution_comes_from_principal_not_client():
    """Regression (2026-12-10 audit): approve endpoints stored the
    client-supplied decided_by string, letting an approver attribute the
    decision to anyone (or 'system'). Attribution must be the authenticated
    principal."""
    a_id, suffix_a = _seed_company("ATTR")
    headers = _auth(a_id)
    with SessionLocal() as db:
        admin_user = db.query(User).filter(User.company_id == a_id, User.username == "admin").one()
        admin_id = admin_user.id

    employee = client.post("/api/v1/hr/employees", json={
        "company_id": a_id, "employee_code": f"EMP-{suffix_a}", "first_name": "Meera",
        "joining_date": str(date.today()),
    }, headers=headers)
    assert employee.status_code == 200, employee.text
    client.post("/api/v1/hr/leave-balances", json={
        "company_id": a_id, "employee_id": employee.json()["id"], "leave_type": "casual",
        "year": date.today().year, "opening_balance": 12,
    }, headers=headers)
    leave = client.post("/api/v1/hr/leave-requests", json={
        "company_id": a_id, "employee_id": employee.json()["id"], "leave_type": "casual",
        "from_date": "2026-12-01", "to_date": "2026-12-02", "reason": "Personal",
    }, headers=headers)
    assert leave.status_code == 200, leave.text

    approve = client.post(f"/api/v1/hr/leave-requests/{leave.json()['id']}/approve",
                          json={"approved": True, "decided_by": "someone-else"}, headers=headers)
    assert approve.status_code == 200, approve.text
    assert approve.json()["approved_by"] == str(admin_id)

    claim = client.post("/api/v1/hr/expense-claims", json={
        "company_id": a_id, "employee_id": employee.json()["id"], "title": "Travel",
        "category": "travel", "amount": "500", "claim_date": "2026-12-01",
    }, headers=headers)
    assert claim.status_code == 200, claim.text
    approve_claim = client.post(f"/api/v1/hr/expense-claims/{claim.json()['id']}/approve",
                                json={"approved": True, "decided_by": "someone-else"}, headers=headers)
    assert approve_claim.status_code == 200, approve_claim.text
    assert approve_claim.json()["approved_by"] == str(admin_id)


def test_sensitive_hr_reads_require_hr_or_payroll_view():
    """Regression (2026-12-10 audit): employee PAN/UAN and all compensation
    data were readable by any data:view holder. Sensitive HR reads now
    require hr:view (employees, expense claims) or payroll:view (salary
    structures, payroll runs, payslips)."""
    a_id, suffix_a = _seed_company("HRVIEW")
    admin_headers = _auth(a_id)
    employee = client.post("/api/v1/hr/employees", json={
        "company_id": a_id, "employee_code": f"EMP-{suffix_a}", "first_name": "Kiran",
        "joining_date": str(date.today()), "pan": "ABCDE1234F", "uan": "100000000001",
    }, headers=admin_headers)
    assert employee.status_code == 200, employee.text

    def _login_as(username, permissions, role_code):
        with SessionLocal() as db:
            role = Role(company_id=a_id, code=role_code, name=role_code, system_role=True)
            db.add(role); db.flush()
            for perm in permissions:
                db.add(RolePermission(role_id=role.id, permission=perm))
            user = User(company_id=a_id, username=username, display_name=username,
                        password_hash=hash_password(PASSWORD))
            db.add(user); db.flush()
            db.add(UserRole(user_id=user.id, role_id=role.id))
            db.commit()
        r = client.post("/api/v1/auth/login", json={"company_id": a_id, "username": username, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    viewer = _login_as("viewer", ("data:view",), "hr_viewer")
    hr_viewer = _login_as("hrviewer", ("data:view", "hr:view", "payroll:view"), "hr_inspector")

    # Generic viewer: operational reference data stays readable...
    assert client.get(f"/api/v1/hr/departments?company_id={a_id}", headers=viewer).status_code == 200
    # ...but PII and compensation do not.
    assert client.get(f"/api/v1/hr/employees?company_id={a_id}", headers=viewer).status_code == 403
    assert client.get(f"/api/v1/hr/salary-structures?company_id={a_id}", headers=viewer).status_code == 403
    assert client.get(f"/api/v1/payroll/runs?company_id={a_id}", headers=viewer).status_code == 403
    assert client.get(f"/api/v1/payroll/payslips?company_id={a_id}", headers=viewer).status_code == 403
    assert client.get(f"/api/v1/hr/expense-claims?company_id={a_id}", headers=viewer).status_code == 403

    assert client.get(f"/api/v1/hr/employees?company_id={a_id}", headers=hr_viewer).status_code == 200
    assert client.get(f"/api/v1/hr/salary-structures?company_id={a_id}", headers=hr_viewer).status_code == 200
    assert client.get(f"/api/v1/payroll/runs?company_id={a_id}", headers=hr_viewer).status_code == 200


def test_hr_deletes_and_payroll_generation_are_audited():
    """Regression (2026-12-10 audit): HR hard deletes and payroll generation
    wrote no audit events at all. Deletes (via _delete) and payroll
    generation must record actor + company."""
    from app.domain.models import AuditEvent

    company_id, suffix = _seed_company("HRAUDIT")
    headers = _auth(company_id)
    with SessionLocal() as db:
        admin_id = db.query(User).filter(User.company_id == company_id, User.username == "admin").one().id

    dept = client.post("/api/v1/hr/departments", json={
        "company_id": company_id, "code": f"D-{suffix}", "name": "Audit Dept",
    }, headers=headers)
    assert dept.status_code == 200, dept.text
    deleted = client.delete(f"/api/v1/hr/departments/{dept.json()['id']}", headers=headers)
    assert deleted.status_code == 200, deleted.text

    employee = client.post("/api/v1/hr/employees", json={
        "company_id": company_id, "employee_code": f"EMP-{suffix}", "first_name": "Audit",
        "joining_date": str(date.today()),
    }, headers=headers)
    assert employee.status_code == 200, employee.text
    structure = client.post("/api/v1/hr/salary-structures", json={
        "company_id": company_id, "employee_id": employee.json()["id"], "effective_from": str(date.today()),
        "basic": "20000", "hra": "5000", "conveyance": "1000", "special_allowance": "4000",
        "pf_applicable": True, "esi_applicable": True, "income_tax": "1000",
    }, headers=headers)
    assert structure.status_code == 200, structure.text
    run = client.post("/api/v1/payroll/runs", json={
        "company_id": company_id, "period_start": "2026-11-01", "period_end": "2026-11-30",
    }, headers=headers)
    assert run.status_code == 200, run.text

    with SessionLocal() as db:
        delete_event = db.query(AuditEvent).filter_by(
            company_id=company_id, action="delete", entity_id=str(dept.json()["id"])).one()
        assert delete_event.entity_type == "hr_departments"
        assert delete_event.actor == str(admin_id)
        create_event = db.query(AuditEvent).filter_by(
            company_id=company_id, action="create", entity_type="hr_departments",
            entity_id=str(dept.json()["id"])).one()
        assert create_event.actor == str(admin_id)
        run_event = db.query(AuditEvent).filter_by(
            company_id=company_id, action="generate", entity_type="hr_payroll_runs",
            entity_id=str(run.json()["id"])).one()
        assert run_event.actor == str(admin_id)


def _create_project(company_id, headers, suffix, budget="100000"):
    r = client.post("/api/v1/projects", json={
        "company_id": company_id, "code": f"PRJ-{suffix}", "name": "Projects depth",
        "start_date": str(date.today()), "status": "active", "budget": budget,
    }, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_project_milestones_crud_and_tenant_scope():
    company_id, suffix = _seed_company("MSA")
    other_id, _ = _seed_company("MSB")
    headers, other_headers = _auth(company_id), _auth(other_id)
    project_id = _create_project(company_id, headers, suffix)

    created = client.post(f"/api/v1/projects/{project_id}/milestones", json={
        "name": "Phase 1 sign-off", "due_date": "2026-12-15", "amount": 25000,
    }, headers=headers)
    assert created.status_code == 200, created.text
    milestone_id = created.json()["id"]
    assert created.json()["status"] == "open"

    listed = client.get(f"/api/v1/projects/{project_id}/milestones", headers=headers)
    assert listed.status_code == 200, listed.text
    assert any(m["id"] == milestone_id for m in listed.json())

    achieved = client.patch(f"/api/v1/projects/{project_id}/milestones/{milestone_id}?status=achieved", headers=headers)
    assert achieved.status_code == 200, achieved.text
    assert achieved.json()["status"] == "achieved"
    assert achieved.json()["achieved_at"]

    # Cross-tenant milestone reads/writes are denied.
    assert client.get(f"/api/v1/projects/{project_id}/milestones", headers=other_headers).status_code == 403
    assert client.patch(f"/api/v1/projects/{project_id}/milestones/{milestone_id}?status=open", headers=other_headers).status_code == 403
    assert client.delete(f"/api/v1/projects/{project_id}/milestones/{milestone_id}", headers=other_headers).status_code == 403

    deleted = client.delete(f"/api/v1/projects/{project_id}/milestones/{milestone_id}", headers=headers)
    assert deleted.status_code == 200, deleted.text
    assert client.get(f"/api/v1/projects/{project_id}/milestones", headers=headers).json() == []


def test_project_profitability_includes_budget_consumption():
    company_id, suffix = _seed_company("PRBUD")
    headers = _auth(company_id)
    project_id = _create_project(company_id, headers, suffix, budget="10000")
    employee = client.post("/api/v1/hr/employees", json={
        "company_id": company_id, "employee_code": f"EMP-{suffix}", "first_name": "Nikhil",
        "joining_date": str(date.today()),
    }, headers=headers).json()

    entry = client.post(f"/api/v1/projects/{project_id}/time-entries", json={
        "company_id": company_id, "project_id": project_id, "employee_id": employee["id"],
        "work_date": str(date.today()), "hours": 10, "billable": True,
        "hourly_rate": 1200, "hourly_cost": 480, "description": "Build work",
    }, headers=headers)
    assert entry.status_code == 200, entry.text

    profit = client.get(f"/api/v1/projects/{project_id}/profitability", headers=headers)
    assert profit.status_code == 200, profit.text
    data = profit.json()
    assert data["budget"] == "10000.00"
    assert data["revenue"] == "12000.00"
    assert data["cost"] == "4800.00"
    assert data["cost_pct_of_budget"] == "48.00"
    assert data["revenue_pct_of_budget"] == "120.00"
    assert data["budget_exceeded"] is False

    client.post(f"/api/v1/projects/{project_id}/time-entries", json={
        "company_id": company_id, "project_id": project_id, "employee_id": employee["id"],
        "work_date": str(date.today()), "hours": 20, "billable": False,
        "hourly_rate": 0, "hourly_cost": 480, "description": "Rework",
    }, headers=headers)
    data = client.get(f"/api/v1/projects/{project_id}/profitability", headers=headers).json()
    assert data["budget_exceeded"] is True


def test_billable_time_to_invoice_draft():
    from app.domain.models import Invoice, Party

    company_id, suffix = _seed_company("BILL")
    other_id, _ = _seed_company("BILLB")
    headers, other_headers = _auth(company_id), _auth(other_id)
    project_id = _create_project(company_id, headers, suffix)
    employee = client.post("/api/v1/hr/employees", json={
        "company_id": company_id, "employee_code": f"EMP-{suffix}", "first_name": "Sara",
        "joining_date": str(date.today()),
    }, headers=headers).json()
    with SessionLocal() as db:
        from app.domain.models import NumberSequence
        db.add(NumberSequence(company_id=company_id, document_type="ar_invoice", prefix="INV", next_number=1, padding=5))
        customer = Party(company_id=company_id, party_type="customer", code=f"CUST-{suffix}", name="Client Co")
        db.add(customer); db.commit()
        customer_id = customer.id

    def _entry(hours, rate, cost, billable=True):
        r = client.post(f"/api/v1/projects/{project_id}/time-entries", json={
            "company_id": company_id, "project_id": project_id, "employee_id": employee["id"],
            "work_date": str(date.today()), "hours": hours, "billable": billable,
            "hourly_rate": rate, "hourly_cost": cost, "description": "Work",
        }, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()["id"]

    e1 = _entry(10, 1200, 480)          # 12000 billable
    e2 = _entry(5, 1000, 400)           # 5000 billable
    e3 = _entry(8, 900, 300, billable=False)  # excluded

    # Cross-tenant billing attempt is denied.
    params = f"customer_id={customer_id}&invoice_date={date.today()}&due_date={date.today()}"
    assert client.post(f"/api/v1/projects/{project_id}/billable-invoice?{params}", headers=other_headers).status_code == 403

    billed = client.post(f"/api/v1/projects/{project_id}/billable-invoice?{params}", headers=headers)
    assert billed.status_code == 200, billed.text
    invoice = billed.json()
    assert invoice["status"] == "draft"
    assert invoice["entries_count"] == 2
    assert invoice["total_amount"] == "17000.00"

    entries = client.get(f"/api/v1/projects/{project_id}/time-entries", headers=headers).json()
    by_id = {e["id"]: e for e in entries}
    assert by_id[e1]["status"] == "invoiced"
    assert by_id[e1]["invoice_id"] == invoice["id"]
    assert by_id[e2]["status"] == "invoiced"
    assert by_id[e3]["status"] == "recorded"

    # Nothing billable remains -> 409, and no second invoice is created.
    again = client.post(f"/api/v1/projects/{project_id}/billable-invoice?{params}", headers=headers)
    assert again.status_code == 409, again.text
    with SessionLocal() as db:
        assert db.query(Invoice).filter_by(company_id=company_id).count() == 1
