"""What a session adds up to: its counted pieces split at midnight, the attendance rows mirrored from them, the counted minutes between two dates, and one session as the API shows it."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.models import Attendance, AuditLog, SystemSetting, User, WorkSession


def _segments(s: WorkSession, now: datetime):
    """Counted (day, start, end|None) pieces of a session, split at midnight."""
    end = s.counted_end if s.status != "open" else None
    last = min(end or now, now)
    cur = s.started_at
    out = []
    while True:
        midnight = datetime.combine(cur.date() + timedelta(days=1), time.min)
        if last < midnight or (end is not None and last == midnight):
            out.append((cur.date(), cur, end))
            break
        out.append((cur.date(), cur, midnight))
        cur = midnight
    return out


def sync_attendance(db: Session, s: WorkSession, now: Optional[datetime] = None) -> None:
    """Rebuild the Attendance rows mirrored from this session (idempotent)."""
    now = now or clock.now()
    db.query(Attendance).filter(Attendance.session_id == s.id).delete(synchronize_session=False)
    for day, a, b in _segments(s, now):
        db.add(Attendance(user_id=s.user_id, branch_id=s.branch_id, work_date=day, check_in=a, check_out=b,
                          shift_name="Session", status="present", notes="", source="session", session_id=s.id))
    db.flush()


def sessions_minutes(db: Session, user_id: int, start: date, end: date, now: Optional[datetime] = None) -> int:
    """Counted minutes of a user between two dates (inclusive), clipped per day."""
    now = now or clock.now()
    total = 0.0
    for s in db.query(WorkSession).filter(WorkSession.user_id == user_id).all():
        for day, a, b in _segments(s, now):
            if start <= day <= end:
                total += max(((b or now) - a).total_seconds(), 0)
    return int(total // 60)


def session_row(s: WorkSession, now: Optional[datetime] = None) -> dict:
    now = now or clock.now()
    end = s.counted_end if s.status != "open" else min(now, now)
    minutes = int(max(((end or now) - s.started_at).total_seconds(), 0) // 60)
    return {
        "id": s.id, "user_id": s.user_id, "branch_id": s.branch_id, "device_id": s.device_id,
        "name_ar": s.user.full_name_ar if s.user else "", "name_en": s.user.full_name_en if s.user else "",
        "role": s.user.role if s.user else "", "status": s.status,
        "started_at": s.started_at.isoformat(), "last_activity_at": s.last_activity_at.isoformat(),
        "ended_at": s.ended_at.isoformat() if s.ended_at else None,
        "counted_end": s.counted_end.isoformat() if s.counted_end else None,
        "start_reason": s.start_reason, "end_reason": s.end_reason, "needs_review": bool(s.needs_review),
        "minutes": minutes, "hours": round(minutes / 60, 2),
    }
