"""Attendance report: lateness, early leave, overtime and absence from each employee's scheduled shift.

The schedule is the text on the employee, e.g. "Morning (09:00 - 17:00)". Employees without a readable time range
are reported with hours only (no lateness, overtime or absence), so nothing is guessed.
The weekly day off is per employee (User.weekly_off, default Friday). Grace period is 10 minutes (query parameter `grace`).
A check-in left open on a past day is capped at the scheduled shift end (or 12 hours without a schedule) and flagged
in unclosed_days, instead of silently counting hours until now.

HTTP routes only: the logic lives in `app.modules.hr.attendance_report_service`."""

from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models import (
    User,
)
from app.schemas import PayrollBonusIn
from app.core.security import get_current_user, require_roles
from app.modules.hr import attendance_report_service

from app.modules.hr.attendance_report_schemas import PayrollLockIn


from app.modules.hr.attendance_report_service import (  # noqa: F401  (names other modules and tests import from here)
    RANGE as _RANGE,
    day_bounds as _day_bounds,
    setting_float as _setting_float,
    pay_block as _pay_block,
    month_ok as _month_ok,
    DEFAULT_WEEKLY_OFF,
    DAY_NUMBERS,
    UNCLOSED_CAP_HOURS,
    PAYROLL_DIVISOR_KEY,
    OT_DAY_KEY,
    OT_NIGHT_KEY,
    parse_weekly_off,
    parse_schedule,
    build_report,
)

router = APIRouter()


@router.get("/api/attendance/report")
def attendance_report(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    branch_id: Optional[int] = Query(default=None),
    grace: int = Query(default=10, ge=0, le=120),
    live: bool = Query(default=False, description="Owner: recompute a locked month instead of reading its frozen numbers."),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return attendance_report_service.attendance_report(month=month, branch_id=branch_id, grace=grace, db=db, current_user=current_user, live=live)


@router.put("/api/payroll/bonus")
def set_payroll_bonus(
    payload: PayrollBonusIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """The owner's manual monthly bonus for an employee (optional, reviewed at month end)."""
    return attendance_report_service.set_payroll_bonus(payload=payload, db=db, current_user=current_user)


@router.get("/api/payroll/locks")
def list_payroll_locks(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    return attendance_report_service.list_payroll_locks(db=db, current_user=current_user)


@router.post("/api/payroll/lock")
def lock_payroll_month(payload: PayrollLockIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Close a finished month: its bonuses stop changing. Only past months can be locked."""
    return attendance_report_service.lock_payroll_month(payload=payload, db=db, current_user=current_user)


@router.post("/api/payroll/unlock")
def unlock_payroll_month(payload: PayrollLockIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Reopen a locked month. A written reason is required and goes to the audit log."""
    return attendance_report_service.unlock_payroll_month(payload=payload, db=db, current_user=current_user)


@router.get("/api/payroll/payslips")
def payslips(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    user_id: Optional[int] = Query(default=None),
    lang: str = Query(default="ar", pattern="^(ar|en)$"),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    live: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Owner only: A4 payslip PDF, one page per employee (or just `user_id`); fmt=xlsx gives the payroll sheet. Read only."""
    return attendance_report_service.payslips(month=month, user_id=user_id, lang=lang, fmt=fmt, db=db, current_user=current_user, live=live)
