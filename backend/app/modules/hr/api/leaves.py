"""Leave records: approved time off (vacation, sick, permission, unpaid).

An admin (manage_staff) records and removes leave for an employee. A leave day is not an absence:
the attendance report counts it separately as leave.
"""
import calendar
from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.monthcheck import check_year_month
from app.core.database import WRITE_LOCK, get_db
from app.shared.dedupe import pg_serialize
from app.models import Leave, User
from app.core.security import log_audit, require_capability
from app.core.permissions import is_owner
from app.modules.hr.payroll_lock import assert_range_open

router = APIRouter()

LEAVE_KINDS = ("vacation", "sick", "permission", "unpaid")
MAX_RANGE_DAYS = 62


class LeaveCreate(BaseModel):
    user_id: int
    date_from: date
    date_to: date
    kind: str = Field(default="vacation")
    hours: Optional[float] = Field(default=None, gt=0, le=16, allow_inf_nan=False)
    note: str = Field(default="", max_length=255)


def _leave_dict(l: Leave, user: Optional[User] = None) -> dict:
    return {
        "id": l.id,
        "user_id": l.user_id,
        "name_en": (user or l.user).full_name_en if (user or l.user) else "",
        "name_ar": (user or l.user).full_name_ar if (user or l.user) else "",
        "date_from": l.date_from.isoformat(),
        "date_to": l.date_to.isoformat(),
        "days": (l.date_to - l.date_from).days + 1,
        "kind": l.kind,
        "hours": l.hours,
        "note": l.note,
        "created_at": l.created_at.isoformat() if l.created_at else None,
    }


@router.get("/api/leaves")
def list_leaves(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    user_id: Optional[int] = Query(default=None),
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    q = db.query(Leave).join(User, Leave.user_id == User.id)
    if not is_owner(current_user) and current_user.branch_id:
        q = q.filter(Leave.branch_id == current_user.branch_id)  # a shift manager sees his own branch only
    if user_id is not None:
        q = q.filter(Leave.user_id == user_id)
    if month:
        y, m = int(month[:4]), int(month[5:])
        check_year_month(y, m)
        first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
        q = q.filter(Leave.date_from <= last, Leave.date_to >= first)
    return [_leave_dict(l) for l in q.order_by(Leave.date_from.desc(), Leave.id.desc()).offset(offset).limit(limit).all()]


@router.post("/api/leaves")
def create_leave(
    payload: LeaveCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    if payload.kind not in LEAVE_KINDS:
        raise ApiError(400, "leave_kind_invalid", f"Unknown leave kind. Use one of: {', '.join(LEAVE_KINDS)}.")
    if payload.date_to < payload.date_from:
        raise ApiError(400, "leave_dates_invalid", "End date is before the start date.")
    if payload.kind == "permission":
        # a permission is partial-day: single day, with the hours he is excused for
        if payload.date_to != payload.date_from:
            raise ApiError(400, "leave_permission_single_day", "A permission is for part of one day; use vacation for full days.")
        if not payload.hours:
            raise ApiError(400, "leave_hours_required", "A permission needs the excused hours.")
    elif payload.hours is not None:
        raise ApiError(400, "leave_hours_not_allowed", "Hours only apply to permission leave.")
    if (payload.date_to - payload.date_from).days + 1 > MAX_RANGE_DAYS:
        raise ApiError(400, "leave_range_too_long", f"Leave range is too long (max {MAX_RANGE_DAYS} days).")
    target = db.query(User).filter(User.id == payload.user_id).first()
    if not target:
        raise ApiError(404, "employee_not_found", "User not found.")
    if not is_owner(current_user) and target.branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "You can only record leave for your own branch.")
    # check and insert under one lock: two requests for overlapping dates could both pass the overlap check
    with WRITE_LOCK:
        pg_serialize(db, "leaves-write")
        assert_range_open(db, payload.date_from, payload.date_to)
        overlap = (
            db.query(Leave)
            .filter(Leave.user_id == target.id, Leave.date_from <= payload.date_to, Leave.date_to >= payload.date_from)
            .first()
        )
        if overlap:
            raise ApiError(400, "leave_overlap", f"Overlaps an existing leave ({overlap.date_from} to {overlap.date_to}).")
        l = Leave(
            user_id=target.id,
            branch_id=target.branch_id,
            date_from=payload.date_from,
            date_to=payload.date_to,
            kind=payload.kind,
            hours=payload.hours if payload.kind == "permission" else None,
            note=payload.note.strip(),
            created_by=current_user.id,
        )
        db.add(l)
        db.flush()
        log_audit(db, "LEAVE_CREATED", "leave", str(l.id), f"Leave {l.kind} for {target.username} {l.date_from}..{l.date_to}", user=current_user)
        db.commit()
    return _leave_dict(l, target)


@router.delete("/api/leaves/{leave_id}")
def delete_leave(
    leave_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    l = db.query(Leave).filter(Leave.id == leave_id).first()
    if not l:
        raise ApiError(404, "leave_not_found", "Leave not found.")
    if not is_owner(current_user) and l.branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "You can only remove leave from your own branch.")
    assert_range_open(db, l.date_from, l.date_to)
    log_audit(db, "LEAVE_DELETED", "leave", str(l.id), f"Removed leave {l.kind} for user {l.user_id} {l.date_from}..{l.date_to}", user=current_user)
    db.delete(l)
    db.commit()
    return {"deleted": True, "id": leave_id}
