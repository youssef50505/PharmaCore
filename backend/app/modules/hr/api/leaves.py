"""Leave records: approved time off (vacation, sick, permission, unpaid).

An admin (manage_staff) records and removes leave for an employee. A leave day is not an absence:
the attendance report counts it separately as leave.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import WRITE_LOCK, get_db
from app.models import User
from app.core.security import require_capability
from app.modules.hr import leave_service as svc
from app.modules.hr.leave_service import MAX_RANGE_DAYS, LEAVE_KINDS  # noqa: F401  (kept importable from the router)
from app.modules.hr.leave_service import _leave_dict  # noqa: F401  (kept importable from the router)

router = APIRouter()


class LeaveCreate(BaseModel):
    user_id: int
    date_from: date
    date_to: date
    kind: str = Field(default="vacation")
    hours: Optional[float] = Field(default=None, gt=0, le=16, allow_inf_nan=False)
    note: str = Field(default="", max_length=255)


@router.get("/api/leaves")
def list_leaves(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    user_id: Optional[int] = Query(default=None),
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    return svc.list_leaves(db, month, user_id, limit, offset, current_user)


@router.post("/api/leaves")
def create_leave(
    payload: LeaveCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    target = svc.check_create(db, payload, current_user)
    # check and insert under one lock: two requests for overlapping dates could both pass the overlap check
    with WRITE_LOCK:
        return svc.create_leave_locked(db, payload, target, current_user)


@router.delete("/api/leaves/{leave_id}")
def delete_leave(
    leave_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    return svc.delete_leave(db, leave_id, current_user)
