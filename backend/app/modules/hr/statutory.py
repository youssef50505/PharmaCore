"""Social insurance and income tax deductions for payroll (issue 241). Every rate, floor, ceiling, exempt
amount and bracket is an owner-entered setting and defaults to 0/empty, so until the owner enters the
current legal rates nothing is deducted and payroll is unchanged. Bracket amounts are MONTHLY figures.
No HTTP here; the payroll report, payslip and payroll run read these."""
import json
from decimal import Decimal, InvalidOperation
from typing import Optional

from sqlalchemy.orm import Session

from decimal import Decimal
from app.models import SystemSetting
from app.shared.services import D, money_round

ZERO = Decimal("0")
HUNDRED = Decimal("100")

INS_EMPLOYEE_PCT_KEY = "payroll_insurance_employee_pct"
INS_EMPLOYER_PCT_KEY = "payroll_insurance_employer_pct"
INS_FLOOR_KEY = "payroll_insurance_floor"            # minimum monthly insurance base, 0 = none
INS_CEILING_KEY = "payroll_insurance_ceiling"        # maximum monthly insurance base, 0 = none
TAX_EXEMPT_KEY = "payroll_tax_exempt_monthly"        # monthly tax-exempt amount
TAX_BRACKETS_KEY = "payroll_tax_brackets"            # JSON [{"up_to": number|null, "pct": number}], ascending, last open-ended

DEFAULTS = {
    INS_EMPLOYEE_PCT_KEY: "0",
    INS_EMPLOYER_PCT_KEY: "0",
    INS_FLOOR_KEY: "0",
    INS_CEILING_KEY: "0",
    TAX_EXEMPT_KEY: "0",
    TAX_BRACKETS_KEY: "[]",
}


def statutory_settings(db: Session, values: Optional[dict] = None) -> dict:
    """All six statutory settings in one query. `values` is a prefetched key->value map so the
    monthly report can fold this into its single settings read; missing keys fall back to DEFAULTS."""
    if values is None:
        rows = db.query(SystemSetting).filter(SystemSetting.key.in_(tuple(DEFAULTS))).all()
        values = {r.key: r.value for r in rows}
    v = {**DEFAULTS, **values}
    try:
        raw = json.loads(v[TAX_BRACKETS_KEY])
        brackets = [((D(str(b["up_to"])) if b.get("up_to") is not None else None), D(str(b["pct"]))) for b in raw]
    except (ValueError, TypeError, KeyError, InvalidOperation):
        brackets = []
    return {
        "ins_employee_pct": D(v[INS_EMPLOYEE_PCT_KEY]),
        "ins_employer_pct": D(v[INS_EMPLOYER_PCT_KEY]),
        "ins_floor": D(v[INS_FLOOR_KEY]),
        "ins_ceiling": D(v[INS_CEILING_KEY]),
        "tax_exempt": D(v[TAX_EXEMPT_KEY]),
        "tax_brackets": brackets,
    }


def insurance_base(gross: Decimal, s: dict) -> Decimal:
    """Monthly insurance base: the gross clamped into the floor..ceiling band (no band by default)."""
    if gross <= 0:
        return ZERO
    base = max(gross, s["ins_floor"])
    if s["ins_ceiling"] > 0:
        base = min(base, s["ins_ceiling"])
    return base


def progressive_tax(taxable: Decimal, brackets: list[tuple[Optional[Decimal], Decimal]]) -> Decimal:
    """Progressive MONTHLY brackets: each slice of the taxable amount is taxed at its bracket's pct."""
    tax = ZERO
    lower = ZERO
    for upper, pct in brackets:
        top = taxable if upper is None else min(taxable, upper)
        if top > lower:
            tax += (top - lower) * pct / HUNDRED
        if upper is None or taxable <= upper:
            break
        lower = upper
    return money_round(tax)


def statutory_deductions(s: dict, gross: Decimal, insured_salary=None, employer_pct=None) -> dict:
    """One employee's month: insurance on the banded base, income tax on gross - exempt - employee insurance.
    The employer share is on the same base; it is never deducted from the employee.
    When the employee has an insured salary set, insurance is charged on it (still banded) instead of the
    real gross; an explicit 0 means no insurance for this employee. Income tax always uses the real gross.
    `employer_pct` is the employee's own employer-share percentage; None falls back to the setting, so an employee
    with no percentage of his own keeps the shop-wide default. A percentage of 0 accrues nothing for him."""
    base = insurance_base(D(str(insured_salary)) if insured_salary is not None else gross, s)
    ins_emp = money_round(base * s["ins_employee_pct"] / HUNDRED)
    pct_er = s["ins_employer_pct"] if employer_pct is None else D(str(employer_pct))
    ins_er = money_round(base * pct_er / HUNDRED)
    taxable = max(ZERO, gross - s["tax_exempt"] - ins_emp)
    return {
        "insurance_base": base,
        "insurance_employee": ins_emp,
        "insurance_employer": ins_er,
        "insurance_employer_pct": pct_er,
        "taxable_income": taxable,
        "income_tax": progressive_tax(taxable, s["tax_brackets"]),
    }
