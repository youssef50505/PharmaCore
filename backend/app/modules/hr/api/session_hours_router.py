"""Lane E endpoints: hours per person per day, forgotten-logout review and correction (shared-device mode)."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, require_capability
from app.models import User
from app.modules.hr.session_hours_service import (
    SessionCorrection,
    attendance_daily_view,
    correct_session_flow,
    sessions_needing_review_view,
    who_is_on_now_view,
)

router = APIRouter()


@router.get("/api/attendance/daily")
def attendance_daily(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Hours per person per day for a month. Owner: everyone, shift manager: own branch, everyone else: only themselves."""
    return attendance_daily_view(month, user_id, db, current_user)


@router.get("/api/attendance/review")
def sessions_needing_review(
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Sessions the system closed as forgotten logouts. Owner/manager fixes each one with the correct end time."""
    return sessions_needing_review_view(limit, offset, db, current_user)


@router.post("/api/sessions/{session_id}/correct")
def correct_session(
    session_id: int,
    payload: SessionCorrection,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Fix a forgotten logout (or a wrong start). A reason is required, the change is audit logged,
    and the mirrored attendance rows are rebuilt so reports and payroll follow."""
    return correct_session_flow(session_id, payload, db, current_user)


@router.get("/api/attendance/on-now")
def who_is_on_now(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Live panel: who is working right now. Open sessions on the shared device, plus anyone still on the
    old manual check-in today (flagged source=manual) so both ways of counting show in one list."""
    return who_is_on_now_view(db, current_user)
