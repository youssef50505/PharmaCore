"""Attendance report: lateness, early leave and absence from each employee's scheduled shift.

The schedule is the text on the employee, e.g. "Morning (09:00 - 17:00)". Employees without a readable time range
are reported with hours only (no lateness or absence), so nothing is guessed.
Weekly day off is Friday. Grace period is 10 minutes (query parameter `grace`).
"""
import calendar
import re
from datetime import date, datetime, time, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Attendance, User
from ..security import get_current_user

router = APIRouter()
WEEKLY_OFF = {4}  # Python weekday(): Friday
_RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*[-\u2013to]+\s*(\d{1,2}):(\d{2})")


def parse_schedule(text: str) -> Optional[tuple[time, time]]:
    m = _RANGE.search(text or "")
    if not m:
        return None
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        return None
    return time(h1, m1), time(h2, m2)


def _day_bounds(day: date, start: time, end: time) -> tuple[datetime, datetime]:
    s = datetime.combine(day, start)
    e = datetime.combine(day, end)
    if e <= s:  # night shift ends the next morning
        e += timedelta(days=1)
    return s, e


@router.get("/api/attendance/report")
def attendance_report(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    branch_id: Optional[int] = Query(default=None),
    grace: int = Query(default=10, ge=0, le=120),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if current_user.role not in ("admin", "shift_manager"):
        raise HTTPException(status_code=403, detail="Not allowed.")
    today = date.today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    if not 1 <= m <= 12:
        raise HTTPException(status_code=400, detail="Invalid month.")
    first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    now = datetime.now()

    uq = db.query(User).filter(User.is_active == True)  # noqa: E712
    if current_user.role != "admin" and current_user.branch_id:
        uq = uq.filter(User.branch_id == current_user.branch_id)
    elif branch_id:
        uq = uq.filter(User.branch_id == branch_id)
    users = uq.order_by(User.id).all()

    recs = db.query(Attendance).filter(Attendance.work_date >= first, Attendance.work_date <= last,
                                       Attendance.user_id.in_([u.id for u in users] or [0])).all()
    by_user: dict[int, dict[date, list[Attendance]]] = {}
    for a in recs:
        by_user.setdefault(a.user_id, {}).setdefault(a.work_date, []).append(a)

    out = []
    for u in users:
        sched = parse_schedule(u.shift_schedule)
        days = by_user.get(u.id, {})
        late_days, early_days, absent_days = [], [], []
        late_min = early_min = 0
        hours = 0.0
        for d, rows in days.items():
            for a in rows:
                if a.check_in:
                    hours += max(((a.check_out or now) - a.check_in).total_seconds(), 0) / 3600
        if sched:
            created = u.created_at.date() if u.created_at else first
            d = first
            while d <= last:
                if d.weekday() not in WEEKLY_OFF and d >= created:
                    s, e = _day_bounds(d, *sched)
                    rows = [a for a in days.get(d, []) if a.check_in]
                    if rows:
                        cin = min(a.check_in for a in rows)
                        late = int((cin - s).total_seconds() // 60)
                        if late > grace:
                            late_days.append({"date": d.isoformat(), "minutes": late})
                            late_min += late
                        outs = [a.check_out for a in rows if a.check_out]
                        if outs and len(outs) == len(rows):
                            early = int((e - max(outs)).total_seconds() // 60)
                            if early > grace:
                                early_days.append({"date": d.isoformat(), "minutes": early})
                                early_min += early
                    elif e < now:  # the whole shift is over and he never checked in
                        absent_days.append(d.isoformat())
                d += timedelta(days=1)
        out.append({
            "user_id": u.id,
            "name_en": u.full_name_en,
            "name_ar": u.full_name_ar,
            "role": u.role,
            "branch_id": u.branch_id,
            "schedule": u.shift_schedule,
            "schedule_known": sched is not None,
            "days_worked": len(days),
            "hours": round(hours, 2),
            "late_count": len(late_days),
            "late_minutes": late_min,
            "late_days": late_days,
            "early_leave_count": len(early_days),
            "early_leave_minutes": early_min,
            "early_days": early_days,
            "absent_count": len(absent_days),
            "absent_days": absent_days,
        })
    return {"month": f"{y:04d}-{m:02d}", "grace_minutes": grace, "weekly_off": "Friday", "employees": out}
