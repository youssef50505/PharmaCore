"""Lane E helpers: hours per person per day (union of session and manual attendance rows) and session correction."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Attendance, User
from app.core import clock
from app.modules.hr.attendance_service import forgotten_checkout_end


def _span(a: Attendance, today: date, now: datetime, schedule: str = "") -> Optional[tuple[datetime, datetime]]:
    """One attendance row as an interval. A forgotten manual checkout on a past day is closed at the shift end or the 12h cap
    (the same rule as the attendance report), an open row today counts until now."""
    if not a.check_in:
        return None
    if a.check_out:
        end = a.check_out
    elif a.work_date >= today:
        end = now
    else:
        end = forgotten_checkout_end(a, schedule)
    end = min(end, now)
    return (a.check_in, end) if end > a.check_in else None


def _union_seconds(spans: list[tuple[datetime, datetime]]) -> float:
    total, cur_s, cur_e = 0.0, None, None
    for s, e in sorted(spans):
        if cur_e is None or s > cur_e:
            if cur_e is not None:
                total += (cur_e - cur_s).total_seconds()
            cur_s, cur_e = s, e
        else:
            cur_e = max(cur_e, e)
    if cur_e is not None:
        total += (cur_e - cur_s).total_seconds()
    return total


def _h(sec: float) -> float:
    return round(max(sec, 0) / 3600, 2)


def daily_hours(db: Session, users: list[User], first: date, last: date, now: Optional[datetime] = None) -> list[dict]:
    """One row per user per day. `hours` is the union of all rows that day, so a manual check-in that overlaps
    a session is not counted twice; `overlap_hours` shows how much was double-booked."""
    now = now or clock.now()
    today = now.date()
    by_id = {u.id: u for u in users}
    recs = db.query(Attendance).filter(Attendance.work_date >= first, Attendance.work_date <= last,
                                       Attendance.user_id.in_(list(by_id) or [0])).all()
    groups: dict[tuple[int, date], list[Attendance]] = defaultdict(list)
    for a in recs:
        groups[(a.user_id, a.work_date)].append(a)
    out = []
    for (uid, day), rows in groups.items():
        u0 = by_id[uid]
        sess = [sp for a in rows if a.source == "session" and (sp := _span(a, today, now, u0.shift_schedule or ""))]
        man = [sp for a in rows if a.source != "session" and (sp := _span(a, today, now, u0.shift_schedule or ""))]
        s_sec, m_sec = _union_seconds(sess), _union_seconds(man)
        all_sec = _union_seconds(sess + man)
        overlap = s_sec + m_sec - all_sec
        u = by_id[uid]
        out.append({
            "user_id": uid, "name_ar": u.full_name_ar, "name_en": u.full_name_en, "role": u.role,
            "work_date": day.isoformat(),
            "session_hours": _h(s_sec), "manual_hours": _h(m_sec), "overlap_hours": _h(overlap),
            "hours": _h(all_sec), "has_overlap": overlap >= 60,
            "sessions": len({a.session_id for a in rows if a.source == "session"}),
            "open": any(a.check_in and not a.check_out for a in rows),
        })
    out.sort(key=lambda r: (r["work_date"], r["user_id"]), reverse=True)
    return out
