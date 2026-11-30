"""Deterministic Indian SME payroll calculations.

The rules are intentionally explicit so that payroll runs can be reproduced and
audited without depending on database state or wall-clock time.
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

PF_WAGE_CEILING = Decimal("15000")
PF_RATE = Decimal("0.12")
ESI_WAGE_CEILING = Decimal("21000")
ESI_EMPLOYEE_RATE = Decimal("0.0075")
ESI_EMPLOYER_RATE = Decimal("0.0175")
PROFESSIONAL_TAX = Decimal("200")


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def leave_days(from_date: date, to_date: date) -> Decimal:
    """Inclusive calendar days for a leave request."""
    if to_date < from_date:
        raise ValueError("to_date cannot be before from_date")
    return Decimal((to_date - from_date).days + 1)


def calculate_payslip(structure, employee=None) -> dict:
    """Calculate one month's salary from a SalaryStructure-like object."""
    basic = money(structure.basic)
    hra = money(structure.hra)
    conveyance = money(structure.conveyance)
    special = money(structure.special_allowance)
    other = money(structure.other_allowances)
    gross = money(basic + hra + conveyance + special + other)

    pf_applicable = bool(getattr(structure, "pf_applicable", True)) and (
        employee is None or bool(getattr(employee, "pf_applicable", True))
    )
    esi_applicable = bool(getattr(structure, "esi_applicable", False)) and (
        employee is None or bool(getattr(employee, "esi_applicable", False))
    )

    pf_base = min(basic, PF_WAGE_CEILING) if pf_applicable else Decimal("0")
    pf_employee = money(pf_base * PF_RATE)
    pf_employer = money(pf_base * PF_RATE)

    esi_base = gross if esi_applicable and gross <= ESI_WAGE_CEILING else Decimal("0")
    esi_employee = money(esi_base * ESI_EMPLOYEE_RATE)
    esi_employer = money(esi_base * ESI_EMPLOYER_RATE)

    configured_pt = money(getattr(structure, "professional_tax", 0))
    professional_tax = configured_pt or (PROFESSIONAL_TAX if gross >= Decimal("20000") else Decimal("0"))
    professional_tax = money(professional_tax)
    income_tax = money(getattr(structure, "income_tax", 0))

    employee_deductions = money(pf_employee + esi_employee + professional_tax + income_tax)
    net_pay = money(gross - employee_deductions)
    components = {
        "basic": str(basic), "hra": str(hra), "conveyance": str(conveyance),
        "special_allowance": str(special), "other_allowances": str(other),
        "gross": str(gross), "pf_employee": str(pf_employee), "pf_employer": str(pf_employer),
        "esi_employee": str(esi_employee), "esi_employer": str(esi_employer),
        "professional_tax": str(professional_tax), "income_tax": str(income_tax),
        "total_deductions": str(employee_deductions), "net_pay": str(net_pay),
    }
    return {
        "basic": basic, "hra": hra, "conveyance": conveyance,
        "special_allowance": special, "other_allowances": other, "gross": gross,
        "pf_employee": pf_employee, "pf_employer": pf_employer,
        "esi_employee": esi_employee, "esi_employer": esi_employer,
        "professional_tax": professional_tax, "income_tax": income_tax,
        "total_deductions": employee_deductions, "net_pay": net_pay,
        "components_json": components,
    }
