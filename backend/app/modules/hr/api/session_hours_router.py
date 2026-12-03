"""Lane E endpoints: hours per person per day, forgotten-logout review and correction (shared-device mode)."""
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from app.core.monthcheck import check_year_month
from app.core.errors import ApiError
from app.core.database import get_db
from app.models import Attendance, User, WorkSession
from app.core.permissions import has_role, is_owner
from app.core.security import get_current_user, log_audit, require_capability
from app.modules.hr.payroll_lock import assert_range_open
from app.modules.hr.session_hours import daily_hours
from app.modules.auth import sessions as S
from app.core import clock

router = APIRouter()


class SessionCorrection(BaseModel):
    ended_at: datetime
    started_at: Optional[datetime] = None
    reason: str = Field(min_length=3, max_length=200)


def _visible_users(db: Session, me: User, user_id: Optional[int]) -> list[User]:
    q = db.query(User).filter(User.is_active == True)  # noqa: E712
    if is_owner(me):
        # both owner names: an "owner"-row account aliases to admin for every require_roles guard, but the
        # literal compare here skipped it and it fell through to own-hours-only
        pass
    elif has_role(me, "shift_manager") and me.branch_id:
        q = q.filter(User.branch_id == me.branch_id)
    else:
        q = q.filter(User.id == me.id)  # cashier, assistant, pharmacist, delivery: own hours only
    users = q.order_by(User.id).all()
    if user_id:
        users = [u for u in users if u.id == user_id]
        if not users:
            raise ApiError(403, "hours_forbidden", "You cannot see this person's hours.")
    return users


def _session_row(s: WorkSession, now: Optional[datetime] = None) -> dict:
    now = now or clock.now()
    end = s.counted_end if s.status != "open" else now
    secs = max(((end or now) - s.started_at).total_seconds(), 0)
    return {
        "id": s.id, "user_id": s.user_id,
        "name_ar": s.user.full_name_ar if s.user else "", "name_en": s.user.full_name_en if s.user else "",
        "role": s.user.role if s.user else "", "device_id": s.device_id,
        "started_at": s.started_at.isoformat(), "ended_at": s.ended_at.isoformat() if s.ended_at else None,
        "counted_end": s.counted_end.isoformat() if s.counted_end else None,
        "status": s.status, "end_reason": s.end_reason, "needs_review": bool(s.needs_review),
        "counted_hours": round(secs / 3600, 2), "hours": round(secs / 3600, 2),
    }


@router.get("/api/attendance/daily")
def attendance_daily(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Hours per person per day for a month. Owner: everyone, shift manager: own branch, everyone else: only themselves."""
    S.sweep(db)
    db.commit()
    today = clock.today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    check_year_month(y, m)
    first = date(y, m, 1)
    last = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
    days = daily_hours(db, _visible_users(db, current_user, user_id), first, last)
    totals: dict[int, dict] = {}
    for d in days:
        t = totals.setdefault(d["user_id"], {"user_id": d["user_id"], "name_ar": d["name_ar"], "name_en": d["name_en"],
                                             "role": d["role"], "hours": 0.0, "days": 0})
        t["hours"] = round(t["hours"] + d["hours"], 2)
        t["days"] += 1
    return {"month": f"{y:04d}-{m:02d}", "days": days, "totals": list(totals.values())}


@router.get("/api/attendance/review")
def sessions_needing_review(
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Sessions the system closed as forgotten logouts. Owner/manager fixes each one with the correct end time."""
    S.sweep(db)
    db.commit()
    q = db.query(WorkSession).options(joinedload(WorkSession.user)).filter(WorkSession.needs_review == True)  # noqa: E712
    if not is_owner(current_user):
        q = q.filter(WorkSession.branch_id == current_user.branch_id)
    return [_session_row(s) for s in q.order_by(WorkSession.started_at.desc(), WorkSession.id.desc()).offset(offset).limit(limit).all()]


@router.post("/api/sessions/{session_id}/correct")
def correct_session(
    session_id: int,
    payload: SessionCorrection,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Fix a forgotten logout (or a wrong start). A reason is required, the change is audit logged,
    and the mirrored attendance rows are rebuilt so reports and payroll follow."""
    s = db.query(WorkSession).options(joinedload(WorkSession.user)).filter(WorkSession.id == session_id).first()
    if not s:
        raise ApiError(404, "session_not_found", "Session not found.")
    if not is_owner(current_user) and s.branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "You can only correct sessions in your own branch.")
    new_start = payload.started_at or s.started_at
    new_end = payload.ended_at
    now = clock.now()
    if new_start > now or new_end > now + timedelta(minutes=5):
        raise ApiError(400, "session_time_future", "Session times cannot be in the future.")
    if new_end <= new_start:
        raise ApiError(400, "session_end_before_start", "Session end must be after its start.")
    if new_end - new_start > timedelta(hours=24):
        raise ApiError(400, "session_too_long", "A session cannot be longer than 24 hours.")
    # a locked payroll month must not move: the correction touches the old days and the new ones
    old_end = s.counted_end or s.started_at
    assert_range_open(db, min(s.started_at, new_start).date(), max(old_end, new_end).date())
    others = db.query(WorkSession).filter(WorkSession.user_id == s.user_id, WorkSession.id != s.id).all()
    for o in others:
        o_end = o.counted_end if o.status != "open" else now
        if o_end and o.started_at < new_end and new_start < o_end:
            raise ApiError(409, "session_overlap", "The corrected time overlaps another session of the same person.")
    old = f"{s.started_at.isoformat(timespec='minutes')} -> {s.counted_end.isoformat(timespec='minutes') if s.counted_end else 'open'}"
    s.started_at = new_start
    s.ended_at = new_end
    s.counted_end = new_end
    if s.status == "open":
        s.end_reason = "forced"
    s.status = "closed" if s.status != "locked" else "locked"
    s.needs_review = False
    db.flush()
    S.sync_attendance(db, s)
    new = f"{new_start.isoformat(timespec='minutes')} -> {new_end.isoformat(timespec='minutes')}"
    log_audit(db, "SESSION_CORRECTED", "work_session", str(s.id),
              f"session {s.id} of user {s.user_id}: {old} => {new}. Reason: {payload.reason}", user=current_user, severity="warning")
    db.commit()
    db.refresh(s)
    return _session_row(s)


@router.get("/api/attendance/on-now")
def who_is_on_now(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Live panel: who is working right now. Open sessions on the shared device, plus anyone still on the
    old manual check-in today (flagged source=manual) so both ways of counting show in one list."""
    S.sweep(db)
    db.commit()
    now = clock.now()
    sq = db.query(WorkSession).options(joinedload(WorkSession.user)).filter(WorkSession.status == "open")
    aq = db.query(Attendance).options(joinedload(Attendance.user)).filter(
        Attendance.source != "session", Attendance.check_in.isnot(None), Attendance.check_out.is_(None),
        Attendance.work_date == clock.today())
    if not is_owner(current_user):
        sq = sq.filter(WorkSession.branch_id == current_user.branch_id)
        aq = aq.filter(Attendance.branch_id == current_user.branch_id)
    out = []
    seen = set()
    for s in sq.order_by(WorkSession.started_at).all():
        seen.add(s.user_id)
        out.append({
            "user_id": s.user_id, "name_ar": s.user.full_name_ar, "name_en": s.user.full_name_en, "role": s.user.role,
            "source": "session", "session_id": s.id, "device_id": s.device_id,
            "started_at": s.started_at.isoformat(), "last_activity_at": s.last_activity_at.isoformat(),
            "minutes_so_far": int((now - s.started_at).total_seconds() // 60),
            "idle_minutes": int(max((now - s.last_activity_at).total_seconds(), 0) // 60),
        })
    for a in aq.order_by(Attendance.check_in).all():
        if a.user_id in seen or not a.user:
            continue
        seen.add(a.user_id)  # one line per person even with several open manual rows
        out.append({
            "user_id": a.user_id, "name_ar": a.user.full_name_ar, "name_en": a.user.full_name_en, "role": a.user.role,
            "source": "manual", "session_id": None, "device_id": None,
            "started_at": a.check_in.isoformat(), "last_activity_at": None,
            "minutes_so_far": int((now - a.check_in).total_seconds() // 60), "idle_minutes": None,
        })
    return {"mode": S.shared_mode_on(db), "count": len(out), "on_now": out, "server_time": now.isoformat()}
