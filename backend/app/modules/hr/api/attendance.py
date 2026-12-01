"""Attendance: my hours, check in and out, corrections, the auto check-out sweep.

HTTP routes only: the logic lives in `app.modules.hr.attendance_service`."""

from typing import Optional
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models import User
from app.schemas import AttendanceCorrection
from app.core.security import get_current_user, require_capability
from app.modules.hr import attendance_service


from app.modules.hr.attendance_service import (  # noqa: F401  (names other modules and tests import from here)
    SCHED_RE as _SCHED_RE,
    hours as _hours,
    attendance_row as _attendance_row,
    AUTO_CHECKOUT_KEY,
    AUTO_CHECKOUT_GRACE_KEY,
    sweep_auto_checkout,
)

router = APIRouter()


@router.get("/api/attendance")
def list_attendance(
    limit: int = Query(default=60, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    response: Response = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows, total = attendance_service.list_attendance(limit=limit, offset=offset, db=db, current_user=current_user)
    response.headers["X-Total-Count"] = str(total)  # the list body stays a plain array; the header carries the full count
    return rows


@router.get("/api/attendance/me")
def my_attendance(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """My own hours for a month (default: this month). Every role can read this, nothing else."""
    return attendance_service.my_attendance(month=month, db=db, current_user=current_user)


@router.post("/api/attendance/toggle")
def toggle_my_attendance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return attendance_service.toggle_my_attendance(db=db, current_user=current_user)


@router.put("/api/attendance/{attendance_id}")
def correct_attendance(
    attendance_id: int,
    payload: AttendanceCorrection,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    """Fix a recorded attendance row (e.g. a forgotten checkout). Every correction is audit logged."""
    return attendance_service.correct_attendance(attendance_id=attendance_id, payload=payload, db=db, current_user=current_user)
