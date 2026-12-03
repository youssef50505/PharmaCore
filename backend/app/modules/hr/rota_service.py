"""Rota maths and the scheduled-vs-actual comparison. No HTTP here: the router in `api/rota.py` calls these, and
the attendance report service reads `compare_rows` for the owner's payroll view."""
import calendar
from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.monthcheck import check_year_month
from app.models import Attendance, Leave, RotaEntry, User
from app.modules.hr.attendance_service import forgotten_checkout_end
from app.modules.hr.session_hours import _union_seconds

def _mins(t: str) -> int:
    return int(t[:2]) * 60 + int(t[3:])


def _span(weekday: int, start: str, end: str) -> tuple[int, int]:
    s = weekday * 1440 + _mins(start)
    e = weekday * 1440 + _mins(end)
    if e <= s:
        e += 1440  # past midnight
    return s, e


def _duration_hours(start: str, end: str) -> float:
    s, e = _span(0, start, end)
    return (e - s) / 60


def compare_rows(db: Session, month: Optional[str], grace: int = 10) -> dict:
    """Scheduled hours from the rota against the hours actually worked, per employee, for one month.
    Days of approved full-day leave are not scheduled. Late and early flags compare the first check-in with the
    first slot start of the day and the last check-out with the last slot end. A shift that is over with no
    check-in is absent. Only days up to now count toward 'scheduled so far' and the flags."""
    today = clock.today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    check_year_month(y, m)
    first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    now = clock.now()
    entries = db.query(RotaEntry).options(joinedload(RotaEntry.user)).filter(RotaEntry.user_id.in_(
        [u.id for u in db.query(User).filter(User.is_active == True)] or [0])).all()  # noqa: E712
    by_user: dict[int, list[RotaEntry]] = {}
    for e in entries:
        by_user.setdefault(e.user_id, []).append(e)
    ids = list(by_user) or [0]
    leave_days: dict[int, set[date]] = {}
    for lv in db.query(Leave).filter(Leave.user_id.in_(ids), Leave.date_from <= last, Leave.date_to >= first, Leave.kind != "permission").all():
        d = max(lv.date_from, first)
        while d <= min(lv.date_to, last):
            leave_days.setdefault(lv.user_id, set()).add(d)
            d += timedelta(days=1)
    att: dict[int, dict[date, list[Attendance]]] = {}
    for a in db.query(Attendance).filter(Attendance.user_id.in_(ids), Attendance.work_date >= first, Attendance.work_date <= last).all():
        att.setdefault(a.user_id, {}).setdefault(a.work_date, []).append(a)

    out = []
    for uid, slots in by_user.items():
        u = slots[0].user
        sched_total = sched_so_far = actual = 0.0
        late, early, absent = [], [], []
        d = first
        while d <= last:
            day_slots = [s for s in slots if s.weekday == d.weekday() and s.created_at.date() <= d]
            if day_slots and d not in leave_days.get(uid, set()):
                day_slots.sort(key=lambda s: s.start_time)
                hrs = sum(_duration_hours(s.start_time, s.end_time) for s in day_slots)
                sched_total += hrs
                first_start = datetime.combine(d, time(int(day_slots[0].start_time[:2]), int(day_slots[0].start_time[3:])))
                ends = []
                for s in day_slots:
                    st = datetime.combine(d, time(int(s.start_time[:2]), int(s.start_time[3:])))
                    ends.append(st + timedelta(hours=_duration_hours(s.start_time, s.end_time)))
                last_end = max(ends)
                if first_start <= now:
                    sched_so_far += hrs
                rows = [a for a in att.get(uid, {}).get(d, []) if a.check_in]
                if rows:
                    cin = min(a.check_in for a in rows)
                    mins = int((cin - first_start).total_seconds() // 60)
                    if mins > grace:
                        late.append({"date": d.isoformat(), "minutes": mins})
                    outs = [a.check_out for a in rows if a.check_out]
                    if outs and len(outs) == len(rows):
                        mins = int((last_end - max(outs)).total_seconds() // 60)
                        if mins > grace:
                            early.append({"date": d.isoformat(), "minutes": mins})
                elif last_end < now:
                    absent.append(d.isoformat())
            d += timedelta(days=1)
        # actual hours: everything worked in the month, even on unscheduled days (extra work shows as a plus)
        for d, rows in att.get(uid, {}).items():
            spans = []
            for a in rows:
                if not a.check_in:
                    continue
                end = a.check_out or (now if d >= today else forgotten_checkout_end(a, u.shift_schedule))
                if end > a.check_in:
                    spans.append((a.check_in, end))
            actual += _union_seconds(spans) / 3600
        out.append({
            "user_id": uid, "name_ar": u.full_name_ar, "name_en": u.full_name_en,
            "scheduled_hours": round(sched_total, 2), "scheduled_so_far": round(sched_so_far, 2),
            "actual_hours": round(actual, 2), "difference": round(actual - sched_so_far, 2),
            "late_count": len(late), "late_minutes": sum(x["minutes"] for x in late), "late_days": late,
            "early_leave_count": len(early), "early_leave_minutes": sum(x["minutes"] for x in early), "early_days": early,
            "absent_count": len(absent), "absent_days": absent,
        })
    out.sort(key=lambda r: r["name_en"])
    return {"month": f"{y:04d}-{m:02d}", "grace_minutes": grace, "employees": out}
