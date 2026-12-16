"""HR, payroll and project timesheet endpoints.

Every write is permission-protected and every read/write is scoped to the
authenticated principal's company (wildcard admins may operate cross-company).
"""
import json
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.timeutil import utcnow
from app.domain.models import (
    Attendance,
    AuditEvent,
    Department,
    Designation,
    Employee,
    ExpenseClaim,
    LeaveBalance,
    LeaveRequest,
    PayrollRun,
    Payslip,
    Project,
    ProjectTask,
    ProjectTimeEntry,
    SalaryStructure,
)
from app.domain.payroll_rules import calculate_payslip, leave_days
from app.security.service import require_permission

from .schemas import (
    AttendanceCreate,
    DepartmentCreate,
    DesignationCreate,
    EmployeeCreate,
    EmployeeUpdate,
    ExpenseClaimCreate,
    ExpenseClaimDecision,
    LeaveBalanceCreate,
    LeaveDecision,
    LeaveRequestCreate,
    PayrollRunCreate,
    ProjectTimeEntryCreate,
    SalaryStructureCreate,
)
from .tenant import entity_for_company, require_company_access

router = APIRouter(prefix="/api/v1")


class EntityPatch(BaseModel):
    """Sparse update body; each endpoint whitelists the fields it accepts."""
    model_config = ConfigDict(extra="allow")


def _commit(db: Session):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Record already exists for this company") from exc


def _employee_for_company(db: Session, company_id: int, employee_id: int | None):
    if employee_id is None:
        return None
    employee = db.get(Employee, employee_id)
    if not employee or employee.company_id != company_id:
        raise HTTPException(404, "Employee not found for company")
    return employee


def _dict(obj, fields):
    return {field: getattr(obj, field) for field in fields}


def _patch(obj, data: EntityPatch, allowed: set[str]):
    updates = {key: value for key, value in data.model_dump(exclude_unset=True).items() if key in allowed}
    if not updates:
        raise HTTPException(400, "No updatable fields provided")
    for key, value in updates.items():
        setattr(obj, key, value)
    return updates


def _audit_hr(db: Session, principal: dict, action: str, entity_type: str, entity_id: int | str,
              details: str = "", company_id: int | None = None) -> None:
    db.add(AuditEvent(company_id=company_id, actor=str(principal["sub"]), action=action,
                      entity_type=entity_type, entity_id=str(entity_id), details=details))


def _delete(db: Session, obj, principal: dict):
    company_id = getattr(obj, "company_id", None)
    entity_type = obj.__class__.__tablename__
    entity_id = obj.id
    db.delete(obj)
    _audit_hr(db, principal, "delete", entity_type, entity_id, company_id=company_id)
    _commit(db)
    return {"deleted": True, "id": entity_id}


DEPARTMENT_FIELDS = ("id", "company_id", "code", "name", "parent_department_id", "active")
DESIGNATION_FIELDS = ("id", "company_id", "code", "name", "level", "active")
EMPLOYEE_FIELDS = ("id", "company_id", "employee_code", "first_name", "last_name", "email", "phone",
                   "department_id", "designation_id", "joining_date", "date_of_birth", "pan", "uan",
                   "pf_applicable", "esi_applicable", "status")
ATTENDANCE_FIELDS = ("id", "company_id", "employee_id", "work_date", "status", "hours", "check_in", "check_out", "notes")
LEAVE_BALANCE_FIELDS = ("id", "company_id", "employee_id", "leave_type", "year", "opening_balance", "used", "balance")
LEAVE_REQUEST_FIELDS = ("id", "company_id", "employee_id", "leave_type", "from_date", "to_date", "reason",
                        "status", "applied_on", "decided_at", "approved_by")
SALARY_FIELDS = ("id", "company_id", "employee_id", "effective_from", "basic", "hra", "conveyance",
                 "special_allowance", "other_allowances", "pf_applicable", "esi_applicable",
                 "professional_tax", "income_tax", "active")
CLAIM_FIELDS = ("id", "company_id", "employee_id", "claim_date", "category", "amount", "description",
                "status", "approved_by", "approved_at")
TIME_FIELDS = ("id", "company_id", "project_id", "employee_id", "task_id", "work_date", "hours",
               "description", "billable", "hourly_rate", "hourly_cost", "amount", "cost", "status", "invoice_id")


# ---- Departments and designations ----
@router.get("/hr/departments")
def list_departments(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(Department).where(Department.company_id == company_id).order_by(Department.code)).all()
    return [_dict(row, DEPARTMENT_FIELDS) for row in rows]


@router.post("/hr/departments")
def create_department(data: DepartmentCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    if data.parent_department_id is not None:
        parent = db.get(Department, data.parent_department_id)
        if not parent or parent.company_id != data.company_id:
            raise HTTPException(404, "Parent department not found for company")
    obj = Department(**data.model_dump())
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_departments", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, DEPARTMENT_FIELDS)


@router.patch("/hr/departments/{department_id}")
def update_department(department_id: int, data: EntityPatch, db: Session = Depends(get_db),
                      principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, Department, department_id, principal, "Department")
    updates = _patch(obj, data, {"code", "name", "parent_department_id", "active"})
    if "parent_department_id" in updates and updates["parent_department_id"] is not None:
        parent = db.get(Department, updates["parent_department_id"])
        if not parent or parent.company_id != obj.company_id or parent.id == obj.id:
            raise HTTPException(404, "Parent department not found for company")
    _audit_hr(db, principal, "update", "hr_departments", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, DEPARTMENT_FIELDS)


@router.delete("/hr/departments/{department_id}")
def delete_department(department_id: int, db: Session = Depends(get_db),
                      principal=Depends(require_permission("hr:write"))):
    return _delete(db, entity_for_company(db, Department, department_id, principal, "Department"), principal)


@router.get("/hr/designations")
def list_designations(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(Designation).where(Designation.company_id == company_id).order_by(Designation.code)).all()
    return [_dict(row, DESIGNATION_FIELDS) for row in rows]


@router.post("/hr/designations")
def create_designation(data: DesignationCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    obj = Designation(**data.model_dump())
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_designations", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, DESIGNATION_FIELDS)


@router.patch("/hr/designations/{designation_id}")
def update_designation(designation_id: int, data: EntityPatch, db: Session = Depends(get_db),
                       principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, Designation, designation_id, principal, "Designation")
    _patch(obj, data, {"code", "name", "level", "active"})
    _audit_hr(db, principal, "update", "hr_designations", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, DESIGNATION_FIELDS)


@router.delete("/hr/designations/{designation_id}")
def delete_designation(designation_id: int, db: Session = Depends(get_db),
                       principal=Depends(require_permission("hr:write"))):
    return _delete(db, entity_for_company(db, Designation, designation_id, principal, "Designation"), principal)


# ---- Employees ----
@router.get("/hr/employees")
def list_employees(company_id: int, status: str | None = None, db: Session = Depends(get_db),
                   principal=Depends(require_permission("hr:view"))):
    require_company_access(principal, company_id)
    q = select(Employee).where(Employee.company_id == company_id)
    if status:
        q = q.where(Employee.status == status)
    rows = db.scalars(q.order_by(Employee.employee_code)).all()
    return [_dict(row, EMPLOYEE_FIELDS) for row in rows]


@router.post("/hr/employees")
def create_employee(data: EmployeeCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    if data.department_id is not None:
        department = db.get(Department, data.department_id)
        if not department or department.company_id != data.company_id:
            raise HTTPException(404, "Department not found for company")
    if data.designation_id is not None:
        designation = db.get(Designation, data.designation_id)
        if not designation or designation.company_id != data.company_id:
            raise HTTPException(404, "Designation not found for company")
    obj = Employee(**data.model_dump())
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_employees", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, EMPLOYEE_FIELDS)


@router.patch("/hr/employees/{employee_id}")
def update_employee(employee_id: int, data: EmployeeUpdate, db: Session = Depends(get_db),
                    principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, Employee, employee_id, principal, "Employee")
    for key, value in data.model_dump(exclude_unset=True).items():
        if key in {"department_id", "designation_id"} and value is not None:
            model = Department if key == "department_id" else Designation
            related = db.get(model, value)
            if not related or related.company_id != obj.company_id:
                raise HTTPException(404, f"{key} not found for company")
        setattr(obj, key, value)
    _audit_hr(db, principal, "update", "hr_employees", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, EMPLOYEE_FIELDS)


@router.delete("/hr/employees/{employee_id}")
def delete_employee(employee_id: int, db: Session = Depends(get_db),
                    principal=Depends(require_permission("hr:write"))):
    return _delete(db, entity_for_company(db, Employee, employee_id, principal, "Employee"), principal)


# ---- Attendance ----
@router.get("/hr/attendance")
def list_attendance(company_id: int, from_date: date | None = None, to_date: date | None = None,
                    db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(Attendance).where(Attendance.company_id == company_id)
    if from_date:
        q = q.where(Attendance.work_date >= from_date)
    if to_date:
        q = q.where(Attendance.work_date <= to_date)
    rows = db.scalars(q.order_by(Attendance.work_date.desc())).all()
    return [_dict(row, ATTENDANCE_FIELDS) for row in rows]


@router.post("/hr/attendance")
def mark_attendance(data: AttendanceCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    _employee_for_company(db, data.company_id, data.employee_id)
    existing = db.scalar(select(Attendance).where(Attendance.company_id == data.company_id,
                                                  Attendance.employee_id == data.employee_id,
                                                  Attendance.work_date == data.work_date))
    if existing:
        for key, value in data.model_dump(exclude={"company_id"}).items():
            setattr(existing, key, value)
        _audit_hr(db, principal, "update", "hr_attendance", existing.id, company_id=data.company_id)
        _commit(db); db.refresh(existing)
        return _dict(existing, ATTENDANCE_FIELDS)
    obj = Attendance(**data.model_dump())
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_attendance", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, ATTENDANCE_FIELDS)


@router.patch("/hr/attendance/{attendance_id}")
def update_attendance(attendance_id: int, data: EntityPatch, db: Session = Depends(get_db),
                      principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, Attendance, attendance_id, principal, "Attendance")
    _patch(obj, data, {"status", "hours", "check_in", "check_out", "notes"})
    _audit_hr(db, principal, "update", "hr_attendance", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, ATTENDANCE_FIELDS)


@router.delete("/hr/attendance/{attendance_id}")
def delete_attendance(attendance_id: int, db: Session = Depends(get_db),
                      principal=Depends(require_permission("hr:write"))):
    return _delete(db, entity_for_company(db, Attendance, attendance_id, principal, "Attendance"), principal)


# ---- Leave management ----
@router.get("/hr/leave-balances")
def list_leave_balances(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(LeaveBalance).where(LeaveBalance.company_id == company_id).order_by(LeaveBalance.leave_type)).all()
    return [_dict(row, LEAVE_BALANCE_FIELDS) for row in rows]


@router.post("/hr/leave-balances")
def create_leave_balance(data: LeaveBalanceCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    _employee_for_company(db, data.company_id, data.employee_id)
    payload = data.model_dump()
    payload["balance"] = data.opening_balance
    obj = LeaveBalance(**payload)
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_leave_balances", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, LEAVE_BALANCE_FIELDS)


@router.patch("/hr/leave-balances/{balance_id}")
def update_leave_balance(balance_id: int, data: EntityPatch, db: Session = Depends(get_db),
                         principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, LeaveBalance, balance_id, principal, "Leave balance")
    _patch(obj, data, {"opening_balance", "used", "balance"})
    _audit_hr(db, principal, "update", "hr_leave_balances", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, LEAVE_BALANCE_FIELDS)


@router.delete("/hr/leave-balances/{balance_id}")
def delete_leave_balance(balance_id: int, db: Session = Depends(get_db),
                         principal=Depends(require_permission("hr:write"))):
    return _delete(db, entity_for_company(db, LeaveBalance, balance_id, principal, "Leave balance"), principal)


@router.get("/hr/leave-requests")
def list_leave_requests(company_id: int, status: str | None = None, db: Session = Depends(get_db),
                        principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(LeaveRequest).where(LeaveRequest.company_id == company_id)
    if status:
        q = q.where(LeaveRequest.status == status)
    rows = db.scalars(q.order_by(LeaveRequest.applied_on.desc())).all()
    return [_dict(row, LEAVE_REQUEST_FIELDS) for row in rows]


@router.post("/hr/leave-requests")
def apply_leave(data: LeaveRequestCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    _employee_for_company(db, data.company_id, data.employee_id)
    if data.to_date < data.from_date:
        raise HTTPException(400, "to_date cannot be before from_date")
    obj = LeaveRequest(**data.model_dump(), status="pending")
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_leave_requests", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, LEAVE_REQUEST_FIELDS)


@router.delete("/hr/leave-requests/{request_id}")
def delete_leave_request(request_id: int, db: Session = Depends(get_db),
                         principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, LeaveRequest, request_id, principal, "Leave request")
    if obj.status != "pending":
        raise HTTPException(409, "Only pending leave requests can be deleted")
    return _delete(db, obj, principal)


@router.post("/hr/leave-requests/{request_id}/approve")
def approve_leave(request_id: int, data: LeaveDecision, db: Session = Depends(get_db),
                  principal=Depends(require_permission("hr:approve"))):
    obj = entity_for_company(db, LeaveRequest, request_id, principal, "Leave request")
    if obj.status != "pending":
        raise HTTPException(409, "Leave request is not pending")
    if data.approved:
        try:
            days = leave_days(obj.from_date, obj.to_date)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        balance = db.scalar(select(LeaveBalance).where(LeaveBalance.company_id == obj.company_id,
                                                       LeaveBalance.employee_id == obj.employee_id,
                                                       LeaveBalance.leave_type == obj.leave_type,
                                                       LeaveBalance.year == obj.from_date.year))
        if not balance:
            raise HTTPException(409, "No leave balance configured for this employee and leave type")
        if balance.balance < days:
            raise HTTPException(409, "Insufficient leave balance")
        balance.balance = Decimal(balance.balance) - days
        balance.used = Decimal(balance.used) + days
        obj.status = "approved"
    else:
        obj.status = "rejected"
    obj.approved_by = str(principal["sub"])
    obj.decided_at = utcnow()
    _audit_hr(db, principal, "approve" if data.approved else "reject", "hr_leave_requests", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, LEAVE_REQUEST_FIELDS)


# ---- Salary structures and payroll ----
@router.get("/hr/salary-structures")
def list_salary_structures(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("payroll:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(SalaryStructure).where(SalaryStructure.company_id == company_id).order_by(SalaryStructure.employee_id)).all()
    return [_dict(row, SALARY_FIELDS) for row in rows]


@router.post("/hr/salary-structures")
def create_salary_structure(data: SalaryStructureCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    _employee_for_company(db, data.company_id, data.employee_id)
    existing = db.scalar(select(SalaryStructure).where(SalaryStructure.company_id == data.company_id,
                                                       SalaryStructure.employee_id == data.employee_id))
    if existing:
        for key, value in data.model_dump().items():
            setattr(existing, key, value)
        _audit_hr(db, principal, "update", "hr_salary_structures", existing.id, company_id=data.company_id)
        _commit(db); db.refresh(existing)
        return _dict(existing, SALARY_FIELDS)
    obj = SalaryStructure(**data.model_dump())
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_salary_structures", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, SALARY_FIELDS)


@router.patch("/hr/salary-structures/{structure_id}")
def update_salary_structure(structure_id: int, data: EntityPatch, db: Session = Depends(get_db),
                            principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, SalaryStructure, structure_id, principal, "Salary structure")
    _patch(obj, data, {"effective_from", "basic", "hra", "conveyance", "special_allowance",
                       "other_allowances", "pf_applicable", "esi_applicable", "professional_tax",
                       "income_tax", "active"})
    _audit_hr(db, principal, "update", "hr_salary_structures", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, SALARY_FIELDS)


@router.delete("/hr/salary-structures/{structure_id}")
def delete_salary_structure(structure_id: int, db: Session = Depends(get_db),
                            principal=Depends(require_permission("hr:write"))):
    return _delete(db, entity_for_company(db, SalaryStructure, structure_id, principal, "Salary structure"), principal)


@router.get("/payroll/runs")
def list_payroll_runs(company_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("payroll:view"))):
    require_company_access(principal, company_id)
    rows = db.scalars(select(PayrollRun).where(PayrollRun.company_id == company_id).order_by(PayrollRun.generated_at.desc())).all()
    return [_dict(row, ("id", "company_id", "period_start", "period_end", "period_label", "status",
                        "generated_by", "generated_at", "employee_count", "total_gross",
                        "total_deductions", "total_net")) for row in rows]


@router.post("/payroll/runs")
def generate_payroll(data: PayrollRunCreate, db: Session = Depends(get_db), principal=Depends(require_permission("payroll:run"))):
    require_company_access(principal, data.company_id)
    if data.period_end < data.period_start:
        raise HTTPException(400, "period_end cannot be before period_start")
    existing = db.scalar(select(PayrollRun).where(PayrollRun.company_id == data.company_id,
                                                  PayrollRun.period_start == data.period_start,
                                                  PayrollRun.period_end == data.period_end))
    if existing:
        raise HTTPException(409, "A payroll run already exists for this period")
    label = data.period_label or data.period_start.strftime("%Y-%m")
    run = PayrollRun(company_id=data.company_id, period_start=data.period_start, period_end=data.period_end,
                     period_label=label, status="generated", generated_by=str(principal["sub"]))
    db.add(run); db.flush()
    structures = db.scalars(select(SalaryStructure).where(SalaryStructure.company_id == data.company_id,
                                                          SalaryStructure.active.is_(True))).all()
    totals = {"gross": Decimal("0"), "deductions": Decimal("0"), "net": Decimal("0")}
    count = 0
    for structure in structures:
        employee = db.get(Employee, structure.employee_id)
        if not employee or employee.company_id != data.company_id or employee.status != "active":
            continue
        calc = calculate_payslip(structure, employee)
        fields = {key: calc[key] for key in ("basic", "hra", "conveyance", "special_allowance",
                                             "other_allowances", "gross", "pf_employee", "pf_employer",
                                             "esi_employee", "esi_employer", "professional_tax",
                                             "income_tax", "total_deductions", "net_pay")}
        slip = Payslip(company_id=data.company_id, payroll_run_id=run.id, employee_id=employee.id,
                       period_label=label, status="generated",
                       components_json=json.dumps(calc["components_json"], sort_keys=True), **fields)
        db.add(slip)
        totals["gross"] += calc["gross"]
        totals["deductions"] += calc["total_deductions"]
        totals["net"] += calc["net_pay"]
        count += 1
    run.employee_count = count
    run.total_gross = totals["gross"]
    run.total_deductions = totals["deductions"]
    run.total_net = totals["net"]
    _audit_hr(db, principal, "generate", "hr_payroll_runs", run.id, f"employees={count}", company_id=data.company_id)
    _commit(db); db.refresh(run)
    return _dict(run, ("id", "company_id", "period_start", "period_end", "period_label", "status",
                       "employee_count", "total_gross", "total_deductions", "total_net"))


@router.get("/payroll/runs/{run_id}/payslips")
def list_payslips(run_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("payroll:view"))):
    run = entity_for_company(db, PayrollRun, run_id, principal, "Payroll run")
    rows = db.scalars(select(Payslip).where(Payslip.company_id == run.company_id,
                                            Payslip.payroll_run_id == run.id).order_by(Payslip.employee_id)).all()
    return [_dict(row, ("id", "company_id", "payroll_run_id", "employee_id", "period_label", "gross",
                        "total_deductions", "net_pay", "status")) for row in rows]


@router.get("/payroll/payslips")
def list_company_payslips(company_id: int, run_id: int | None = None, db: Session = Depends(get_db),
                          principal=Depends(require_permission("payroll:view"))):
    require_company_access(principal, company_id)
    q = select(Payslip).where(Payslip.company_id == company_id)
    if run_id is not None:
        run = db.get(PayrollRun, run_id)
        if not run or run.company_id != company_id:
            raise HTTPException(404, "Payroll run not found for company")
        q = q.where(Payslip.payroll_run_id == run_id)
    rows = db.scalars(q.order_by(Payslip.payroll_run_id.desc(), Payslip.employee_id)).all()
    return [_dict(row, ("id", "company_id", "payroll_run_id", "employee_id", "period_label",
                        "gross", "total_deductions", "net_pay", "status")) for row in rows]


@router.get("/payroll/payslips/{payslip_id}")
def get_payslip(payslip_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("payroll:view"))):
    obj = entity_for_company(db, Payslip, payslip_id, principal, "Payslip")
    result = _dict(obj, ("id", "company_id", "payroll_run_id", "employee_id", "period_label", "basic",
                         "hra", "conveyance", "special_allowance", "other_allowances", "gross",
                         "pf_employee", "pf_employer", "esi_employee", "esi_employer", "professional_tax",
                         "income_tax", "total_deductions", "net_pay", "status"))
    result["components"] = json.loads(obj.components_json or "{}")
    return result


@router.get("/payroll/runs/{run_id}/statutory-summary")
def statutory_summary(run_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("payroll:view"))):
    run = entity_for_company(db, PayrollRun, run_id, principal, "Payroll run")
    slips = db.scalars(select(Payslip).where(Payslip.payroll_run_id == run.id)).all()

    def total(field):
        return sum((Decimal(getattr(s, field) or 0) for s in slips), Decimal("0")).quantize(Decimal("0.01"))

    return {
        "run_id": run.id, "company_id": run.company_id, "period_label": run.period_label,
        "period_start": run.period_start, "period_end": run.period_end, "status": run.status,
        "employee_count": len(slips),
        "totals": {
            "gross": str(total("gross")), "pf_employee": str(total("pf_employee")),
            "pf_employer": str(total("pf_employer")), "esi_employee": str(total("esi_employee")),
            "esi_employer": str(total("esi_employer")), "professional_tax": str(total("professional_tax")),
            "income_tax": str(total("income_tax")), "total_deductions": str(total("total_deductions")),
            "net_pay": str(total("net_pay")),
        },
    }


@router.get("/payroll/runs/{run_id}/statutory-register")
def statutory_register(run_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("payroll:view"))):
    """Per-employee statutory register (PF/ESI/PT/TDS) for challan preparation."""
    run = entity_for_company(db, PayrollRun, run_id, principal, "Payroll run")
    slips = db.scalars(select(Payslip).where(Payslip.payroll_run_id == run.id)).all()
    rows = []
    for slip in slips:
        employee = db.get(Employee, slip.employee_id)
        rows.append({
            "employee_id": slip.employee_id,
            "employee_code": employee.employee_code if employee else None,
            "name": " ".join(x for x in [employee.first_name if employee else "", employee.last_name if employee else ""] if x),
            "uan": employee.uan if employee else None,
            "pan": employee.pan if employee else None,
            "gross": str(slip.gross), "pf_employee": str(slip.pf_employee),
            "pf_employer": str(slip.pf_employer), "esi_employee": str(slip.esi_employee),
            "esi_employer": str(slip.esi_employer), "professional_tax": str(slip.professional_tax),
            "income_tax": str(slip.income_tax), "total_deductions": str(slip.total_deductions),
            "net_pay": str(slip.net_pay),
        })
    rows.sort(key=lambda r: (r["employee_code"] or "", r["employee_id"]))
    return rows


@router.delete("/payroll/payslips/{payslip_id}")
def delete_payslip(payslip_id: int, db: Session = Depends(get_db),
                   principal=Depends(require_permission("payroll:run"))):
    return _delete(db, entity_for_company(db, Payslip, payslip_id, principal, "Payslip"), principal)


@router.delete("/payroll/runs/{run_id}")
def delete_payroll_run(run_id: int, db: Session = Depends(get_db),
                       principal=Depends(require_permission("payroll:run"))):
    run = entity_for_company(db, PayrollRun, run_id, principal, "Payroll run")
    for slip in db.scalars(select(Payslip).where(Payslip.payroll_run_id == run.id)).all():
        db.delete(slip)
    db.delete(run)
    _audit_hr(db, principal, "delete", "hr_payroll_runs", run.id, company_id=run.company_id)
    _commit(db)
    return {"deleted": True, "id": run_id}


# ---- Expense claims ----
@router.get("/hr/expense-claims")
def list_expense_claims(company_id: int, status: str | None = None, db: Session = Depends(get_db),
                        principal=Depends(require_permission("hr:view"))):
    require_company_access(principal, company_id)
    q = select(ExpenseClaim).where(ExpenseClaim.company_id == company_id)
    if status:
        q = q.where(ExpenseClaim.status == status)
    rows = db.scalars(q.order_by(ExpenseClaim.claim_date.desc())).all()
    return [_dict(row, CLAIM_FIELDS) for row in rows]


@router.post("/hr/expense-claims")
def create_expense_claim(data: ExpenseClaimCreate, db: Session = Depends(get_db), principal=Depends(require_permission("hr:write"))):
    require_company_access(principal, data.company_id)
    _employee_for_company(db, data.company_id, data.employee_id)
    obj = ExpenseClaim(**data.model_dump(), status="pending")
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "hr_expense_claims", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, CLAIM_FIELDS)


@router.patch("/hr/expense-claims/{claim_id}")
def update_expense_claim(claim_id: int, data: EntityPatch, db: Session = Depends(get_db),
                         principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, ExpenseClaim, claim_id, principal, "Expense claim")
    if obj.status != "pending":
        raise HTTPException(409, "Only pending expense claims can be edited")
    _patch(obj, data, {"claim_date", "category", "amount", "description"})
    _audit_hr(db, principal, "update", "hr_expense_claims", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, CLAIM_FIELDS)


@router.delete("/hr/expense-claims/{claim_id}")
def delete_expense_claim(claim_id: int, db: Session = Depends(get_db),
                         principal=Depends(require_permission("hr:write"))):
    obj = entity_for_company(db, ExpenseClaim, claim_id, principal, "Expense claim")
    if obj.status != "pending":
        raise HTTPException(409, "Only pending expense claims can be deleted")
    return _delete(db, obj, principal)


@router.post("/hr/expense-claims/{claim_id}/approve")
def approve_expense_claim(claim_id: int, data: ExpenseClaimDecision, db: Session = Depends(get_db),
                          principal=Depends(require_permission("hr:approve"))):
    obj = entity_for_company(db, ExpenseClaim, claim_id, principal, "Expense claim")
    if obj.status != "pending":
        raise HTTPException(409, "Expense claim is not pending")
    obj.status = "approved" if data.approved else "rejected"
    obj.approved_by = str(principal["sub"])
    obj.approved_at = utcnow()
    _audit_hr(db, principal, "approve" if data.approved else "reject", "hr_expense_claims", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, CLAIM_FIELDS)


# ---- Project timesheets ----
@router.get("/hr/time-entries")
def list_company_time_entries(company_id: int, project_id: int | None = None, db: Session = Depends(get_db),
                              principal=Depends(require_permission("data:view"))):
    require_company_access(principal, company_id)
    q = select(ProjectTimeEntry).where(ProjectTimeEntry.company_id == company_id)
    if project_id is not None:
        project = db.get(Project, project_id)
        if not project or project.company_id != company_id:
            raise HTTPException(404, "Project not found for company")
        q = q.where(ProjectTimeEntry.project_id == project_id)
    rows = db.scalars(q.order_by(ProjectTimeEntry.work_date.desc())).all()
    return [_dict(row, TIME_FIELDS) for row in rows]


@router.get("/projects/{project_id}/time-entries")
def list_time_entries(project_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    rows = db.scalars(select(ProjectTimeEntry).where(ProjectTimeEntry.company_id == project.company_id,
                                                     ProjectTimeEntry.project_id == project.id).order_by(ProjectTimeEntry.work_date.desc())).all()
    return [_dict(row, TIME_FIELDS) for row in rows]


@router.post("/projects/{project_id}/time-entries")
def create_time_entry(project_id: int, data: ProjectTimeEntryCreate, db: Session = Depends(get_db),
                      principal=Depends(require_permission("data:write"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    require_company_access(principal, data.company_id)
    if data.company_id != project.company_id or data.project_id != project.id:
        raise HTTPException(400, "Time entry does not match the project")
    if data.task_id is not None:
        task = db.get(ProjectTask, data.task_id)
        if not task or task.project_id != project.id:
            raise HTTPException(404, "Project task not found for project")
    _employee_for_company(db, project.company_id, data.employee_id)
    payload = data.model_dump()
    amount = Decimal(data.hours) * Decimal(data.hourly_rate)
    cost = Decimal(data.hours) * Decimal(data.hourly_cost)
    obj = ProjectTimeEntry(**payload, amount=amount, cost=cost, status="recorded")
    db.add(obj); db.flush()
    _audit_hr(db, principal, "create", "project_time_entries", obj.id, company_id=data.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, TIME_FIELDS)


@router.patch("/projects/{project_id}/time-entries/{entry_id}")
def update_time_entry(project_id: int, entry_id: int, data: EntityPatch, db: Session = Depends(get_db),
                      principal=Depends(require_permission("data:write"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    obj = entity_for_company(db, ProjectTimeEntry, entry_id, principal, "Time entry")
    if obj.project_id != project.id or obj.company_id != project.company_id:
        raise HTTPException(404, "Time entry not found for project")
    allowed = {"work_date", "hours", "description", "billable", "hourly_rate", "hourly_cost", "status"}
    updates = {key: value for key, value in data.model_dump(exclude_unset=True).items() if key in allowed}
    if not updates:
        raise HTTPException(400, "No updatable fields provided")
    for key, value in updates.items():
        setattr(obj, key, value)
    obj.amount = Decimal(obj.hours) * Decimal(obj.hourly_rate)
    obj.cost = Decimal(obj.hours) * Decimal(obj.hourly_cost)
    _audit_hr(db, principal, "update", "project_time_entries", obj.id, company_id=obj.company_id)
    _commit(db); db.refresh(obj)
    return _dict(obj, TIME_FIELDS)


@router.delete("/projects/{project_id}/time-entries/{entry_id}")
def delete_time_entry(project_id: int, entry_id: int, db: Session = Depends(get_db),
                      principal=Depends(require_permission("data:write"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    obj = entity_for_company(db, ProjectTimeEntry, entry_id, principal, "Time entry")
    if obj.project_id != project.id or obj.company_id != project.company_id:
        raise HTTPException(404, "Time entry not found for project")
    return _delete(db, obj, principal)


@router.get("/projects/{project_id}/profitability")
def project_profitability(project_id: int, db: Session = Depends(get_db), principal=Depends(require_permission("data:view"))):
    project = entity_for_company(db, Project, project_id, principal, "Project")
    entries = db.scalars(select(ProjectTimeEntry).where(ProjectTimeEntry.company_id == project.company_id,
                                                        ProjectTimeEntry.project_id == project.id)).all()
    hours = sum((Decimal(e.hours) for e in entries), Decimal("0"))
    revenue = sum((Decimal(e.amount) for e in entries if e.billable), Decimal("0"))
    cost = sum((Decimal(e.cost) for e in entries), Decimal("0"))
    budget = Decimal(project.budget or 0)
    cost_pct = (cost / budget * Decimal("100")).quantize(Decimal("0.01")) if budget > 0 else None
    revenue_pct = (revenue / budget * Decimal("100")).quantize(Decimal("0.01")) if budget > 0 else None
    return {"project_id": project.id, "company_id": project.company_id,
            "entries": len(entries), "hours": str(hours), "revenue": str(revenue),
            "cost": str(cost), "margin": str(revenue - cost),
            "budget": str(budget.quantize(Decimal("0.01"))),
            "cost_pct_of_budget": str(cost_pct) if cost_pct is not None else None,
            "revenue_pct_of_budget": str(revenue_pct) if revenue_pct is not None else None,
            "budget_exceeded": bool(budget > 0 and cost > budget)}
