"""Payroll that a payroll run already paid, so the profit and loss stops estimating it.

The estimate deducts each active employee's base salary. A run pays the frozen sheet (hours worked, bonus, minus
installments), which can be far below the base salary. Once an employee is paid for a month, that month is settled: the
estimate for him is dropped, and the run's expense is not allowed to cover the estimate of employees still unpaid."""
import calendar
from datetime import date
from typing import Optional

from sqlalchemy.orm import Session

from decimal import Decimal
from app.models import Expense, PayrollPayment, User
from app.shared.services import D


def paid_payroll(db: Session, start: date, end: date, branch_id: Optional[int]) -> tuple[list[tuple[Decimal, date, date]], Decimal]:
    """(active employees paid by a run for a month that overlaps start..end, as (salary, month first, month last);
    total of the run's salaries expenses dated inside start..end)."""
    months = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    rows = (db.query(PayrollPayment, User, Expense).join(User, User.id == PayrollPayment.user_id)
            .outerjoin(Expense, Expense.id == PayrollPayment.expense_id).filter(PayrollPayment.month.in_(months)).all())
    paid, in_range = [], Decimal("0")
    for p, u, e in rows:
        if e is not None and start <= e.expense_date <= end and (not branch_id or e.branch_id == branch_id):
            in_range += D(e.amount)
        if u.is_active and (not branch_id or u.branch_id == branch_id):
            yy, mm = int(p.month[:4]), int(p.month[5:])
            paid.append((D(u.salary or 0), date(yy, mm, 1), date(yy, mm, calendar.monthrange(yy, mm)[1])))
    return paid, in_range


def withheld_parts(db: Session, start: date, end: date, branch_id: Optional[int] = None) -> dict[int, dict]:
    """Payroll expense id -> what that pay withheld beyond the net: insurance, income tax and the advance installments
    of advances whose own cash movement is posted, plus the branch the expense belongs to.

    Only a payment recorded after migration 0076 carries these (the run fills them from the frozen sheet). An older
    payment has NULL there and is absent from this map, so it books exactly as it did before."""
    q = (db.query(PayrollPayment.expense_id, PayrollPayment.insurance_withheld, PayrollPayment.tax_withheld,
                  PayrollPayment.advance_booked, Expense.branch_id)
         .join(Expense, Expense.id == PayrollPayment.expense_id)
         .filter(Expense.expense_date >= start, Expense.expense_date <= end,
                 PayrollPayment.insurance_withheld.isnot(None)))
    if branch_id:
        q = q.filter(Expense.branch_id == branch_id)
    return {eid: {"insurance": D(ins or 0), "tax": D(tax or 0), "advance": D(adv or 0), "branch_id": bid}
            for eid, ins, tax, adv, bid in q.all()}


def withheld_total(parts: dict[int, dict]) -> Decimal:
    """What a period's pays withheld beyond their net expenses, all together."""
    return sum((p["insurance"] + p["tax"] + p["advance"] for p in parts.values()), Decimal("0"))


def employer_insurance_parts(db: Session, start: date, end: date, branch_id: Optional[int] = None) -> dict[int, dict]:
    """Payroll expense id -> the employer's own insurance share that pay accrues, plus its branch.

    Only a payment made after migration 0077 carries it. An older payment has NULL there and is absent from this map,
    so nothing is accrued for it and a recorded month keeps the figure it had."""
    q = (db.query(PayrollPayment.expense_id, PayrollPayment.employer_insurance, Expense.branch_id)
         .join(Expense, Expense.id == PayrollPayment.expense_id)
         .filter(Expense.expense_date >= start, Expense.expense_date <= end,
                 PayrollPayment.employer_insurance.isnot(None), PayrollPayment.employer_insurance > 0))
    if branch_id:
        q = q.filter(Expense.branch_id == branch_id)
    return {eid: {"amount": D(amt or 0), "branch_id": bid} for eid, amt, bid in q.all()}


def employer_insurance_total(parts: dict[int, dict]) -> Decimal:
    """What a period's pays accrue as the employer's own insurance share, all together."""
    return sum((p["amount"] for p in parts.values()), Decimal("0"))
