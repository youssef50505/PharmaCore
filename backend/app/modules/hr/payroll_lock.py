"""A locked payroll month must not move: edits that change that month's pay answer 409 `payroll_month_locked`.
(docs/architecture/payroll-month-lock.md, rule 4. Bonus edits were already guarded; this covers the rest.)"""
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.models import PayrollMonthLock


def months_between(first: date, last: date) -> list[str]:
    out, d = [], date(first.year, first.month, 1)
    while d <= last:
        out.append(f"{d.year:04d}-{d.month:02d}")
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return out


def assert_months_open(db: Session, months: list[str]) -> None:
    if months and db.query(PayrollMonthLock).filter(PayrollMonthLock.month.in_(months)).first():
        raise ApiError(409, "payroll_month_locked", "payroll_month_locked: this payroll month is locked. Unlock it (with a reason) before changing it.")


def assert_range_open(db: Session, first: date, last: date) -> None:
    assert_months_open(db, months_between(first, last))
