"""Payroll that a payroll run already paid, so the profit and loss stops estimating it.

The estimate deducts each active employee's base salary. A run pays the frozen sheet (hours worked, bonus, minus
installments), which can be far below the base salary. Once an employee is paid for a month, that month is settled: the
estimate for him is dropped, and the run's expense is not allowed to cover the estimate of employees still unpaid."""
import calendar
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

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
