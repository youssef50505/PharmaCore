"""Rota rules, slot reads and writes, and the scheduled-vs-actual comparison. No HTTP here: the router in `api/rota.py`
calls these (it keeps the per-process WRITE_LOCK around the writers), and the attendance report service reads
`compare_rows` for the owner's payroll view."""
import calendar
from datetime import date, datetime, time, timedelta
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.errors import ApiError
from app.core.security import log_audit
from app.shared.dedupe import pg_serialize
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


def _rota_by_user(db: Session) -> dict[int, list[RotaEntry]]:
    """Every active employee's rota slots, grouped by employee. An employee with no slots is left out."""
    entries = db.query(RotaEntry).options(joinedload(RotaEntry.user)).filter(RotaEntry.user_id.in_(
        [u.id for u in db.query(User).filter(User.is_active == True)] or [0])).all()  # noqa: E712
    by_user: dict[int, list[RotaEntry]] = {}
    for e in entries:
        by_user.setdefault(e.user_id, []).append(e)
    return by_user


def _leave_days(db: Session, ids: list[int], first: date, last: date) -> dict[int, set[date]]:
    """The days each employee is on approved full-day leave inside the month (a permission is not a day off)."""
    out: dict[int, set[date]] = {}
    for lv in db.query(Leave).filter(Leave.user_id.in_(ids), Leave.date_from <= last, Leave.date_to >= first, Leave.kind != "permission").all():
        d = max(lv.date_from, first)
        while d <= min(lv.date_to, last):
            out.setdefault(lv.user_id, set()).add(d)
            d += timedelta(days=1)
    return out


def _attendance_by_day(db: Session, ids: list[int], first: date, last: date) -> dict[int, dict[date, list[Attendance]]]:
    """Every attendance row in the month, grouped by employee and then by day."""
    out: dict[int, dict[date, list[Attendance]]] = {}
    for a in db.query(Attendance).filter(Attendance.user_id.in_(ids), Attendance.work_date >= first, Attendance.work_date <= last).all():
        out.setdefault(a.user_id, {}).setdefault(a.work_date, []).append(a)
    return out


def _day_slots(slots: list[RotaEntry], d: date) -> list[RotaEntry]:
    """The slots that apply on `d`: the same weekday, added to the rota before that day, earliest first."""
    day_slots = [s for s in slots if s.weekday == d.weekday() and s.created_at.date() <= d]
    day_slots.sort(key=lambda s: s.start_time)
    return day_slots


def _day_window(day_slots: list[RotaEntry], d: date) -> tuple[datetime, datetime]:
    """The day's first start and its last end: the two marks a late arrival and an early leave compare with."""
    first_start = datetime.combine(d, time(int(day_slots[0].start_time[:2]), int(day_slots[0].start_time[3:])))
    ends = []
    for s in day_slots:
        st = datetime.combine(d, time(int(s.start_time[:2]), int(s.start_time[3:])))
        ends.append(st + timedelta(hours=_duration_hours(s.start_time, s.end_time)))
    return first_start, max(ends)


def _day_flags(rows: list[Attendance], first_start: datetime, last_end: datetime, d: date,
               grace: int) -> tuple[Optional[dict], Optional[dict]]:
    """The day's late-arrival and early-leave entries, each only once it is past the grace window. An early leave
    is only claimed when every row of the day has a check-out: an open one is not an early leave."""
    late = early = None
    if rows:
        mins = int((min(a.check_in for a in rows) - first_start).total_seconds() // 60)
        if mins > grace:
            late = {"date": d.isoformat(), "minutes": mins}
        outs = [a.check_out for a in rows if a.check_out]
        if outs and len(outs) == len(rows):
            mins = int((last_end - max(outs)).total_seconds() // 60)
            if mins > grace:
                early = {"date": d.isoformat(), "minutes": mins}
    return late, early


def _worked_hours(rows: list[Attendance], d: date, today: date, now: datetime, user: User) -> float:
    """Hours worked on `d`: overlapping spans merged, an open check-out closed where it would have been."""
    spans = []
    for a in rows:
        if not a.check_in:
            continue
        end = a.check_out or (now if d >= today else forgotten_checkout_end(a, user.shift_schedule))
        if end > a.check_in:
            spans.append((a.check_in, end))
    return _union_seconds(spans) / 3600


def _employee_summary(uid: int, slots: list[RotaEntry], leave: set[date], days_att: dict[date, list[Attendance]],
                      first: date, last: date, now: datetime, today: date, grace: int) -> dict:
    """One employee's month: scheduled hours (all of it and up to now), actual hours, and the late, early and
    absent days behind them."""
    u = slots[0].user
    sched_total = sched_so_far = actual = 0.0
    late, early, absent = [], [], []
    d = first
    while d <= last:
        day_slots = _day_slots(slots, d)
        if day_slots and d not in leave:
            hrs = sum(_duration_hours(s.start_time, s.end_time) for s in day_slots)
            sched_total += hrs
            first_start, last_end = _day_window(day_slots, d)
            if first_start <= now:
                sched_so_far += hrs
            rows = [a for a in days_att.get(d, []) if a.check_in]
            day_late, day_early = _day_flags(rows, first_start, last_end, d, grace)
            if day_late:
                late.append(day_late)
            if day_early:
                early.append(day_early)
            if not rows and last_end < now:
                absent.append(d.isoformat())
        d += timedelta(days=1)
    # actual hours: everything worked in the month, even on unscheduled days (extra work shows as a plus)
    for d, rows in days_att.items():
        actual += _worked_hours(rows, d, today, now, u)
    return {
        "user_id": uid, "name_ar": u.full_name_ar, "name_en": u.full_name_en,
        "scheduled_hours": round(sched_total, 2), "scheduled_so_far": round(sched_so_far, 2),
        "actual_hours": round(actual, 2), "difference": round(actual - sched_so_far, 2),
        "late_count": len(late), "late_minutes": sum(x["minutes"] for x in late), "late_days": late,
        "early_leave_count": len(early), "early_leave_minutes": sum(x["minutes"] for x in early), "early_days": early,
        "absent_count": len(absent), "absent_days": absent,
    }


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
    by_user = _rota_by_user(db)
    ids = list(by_user) or [0]
    leave_days = _leave_days(db, ids, first, last)
    att = _attendance_by_day(db, ids, first, last)
    out = [_employee_summary(uid, slots, leave_days.get(uid, set()), att.get(uid, {}), first, last, now, today, grace)
           for uid, slots in by_user.items()]
    out.sort(key=lambda r: r["name_en"])
    return {"month": f"{y:04d}-{m:02d}", "grace_minutes": grace, "employees": out}


DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


WEEK_MINUTES = 7 * 1440


MAX_WEEK_HOURS = 60


_AR_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")  # Arabic warning text carries Arabic-Indic digits, like the rest of the AR catalog


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    # the week wraps (Sunday night into Monday), so compare with the other slot shifted a week both ways
    return any(a[0] < b[1] + k and b[0] + k < a[1] for k in (-WEEK_MINUTES, 0, WEEK_MINUTES))


def _monday(d: Optional[date]) -> date:
    d = d or clock.today()
    return d - timedelta(days=d.weekday())


def _off_days(user: User) -> set[int]:
    names = {n.strip().lower() for n in (user.weekly_off or "").split(",") if n.strip()}
    return {i for i, n in enumerate(DAY_NAMES) if n.lower() in names}


def _warnings(db: Session, entries: list[RotaEntry], week_start: date) -> dict[int, list[dict]]:
    """Warnings per entry id, plus the key -user_id for week-level warnings (hours)."""
    out: dict[int, list[dict]] = {}
    users = {e.user_id: e.user for e in entries}
    week_end = week_start + timedelta(days=6)
    leaves = db.query(Leave).filter(Leave.user_id.in_(list(users) or [0]), Leave.date_from <= week_end, Leave.date_to >= week_start).all()
    hours: dict[int, float] = {}
    for e in entries:
        w = out.setdefault(e.id, [])
        hours[e.user_id] = hours.get(e.user_id, 0) + _duration_hours(e.start_time, e.end_time)
        if e.weekday in _off_days(users[e.user_id]):
            w.append({"code": "day_off", "message_ar": "هذا اليوم هو إجازته الأسبوعية", "message_en": "This is the employee's weekly day off"})
        day = week_start + timedelta(days=e.weekday)
        for lv in leaves:
            if lv.user_id == e.user_id and lv.date_from <= day <= lv.date_to and lv.kind != "permission":
                w.append({"code": "on_leave", "message_ar": "الموظف في إجازة معتمدة في هذا اليوم", "message_en": "Employee is on approved leave that day"})
                break
    for e in entries:
        if hours[e.user_id] > MAX_WEEK_HOURS:
            out[e.id].append({"code": "week_hours",
                              "message_ar": f"إجمالي ساعات الأسبوع {hours[e.user_id]:.0f} ساعة (أكثر من {MAX_WEEK_HOURS})".translate(_AR_DIGITS),
                              "message_en": f"Weekly total is {hours[e.user_id]:.0f} h (over {MAX_WEEK_HOURS})"})
    return out


def _row(e: RotaEntry, warnings: Optional[list] = None) -> dict:
    return {"id": e.id, "user_id": e.user_id, "name_ar": e.user.full_name_ar if e.user else "", "name_en": e.user.full_name_en if e.user else "",
            "weekday": e.weekday, "start_time": e.start_time, "end_time": e.end_time, "overnight": _mins(e.end_time) <= _mins(e.start_time),
            "hours": _duration_hours(e.start_time, e.end_time), "note": e.note or "", "warnings": warnings or []}


def _check_overlap(db: Session, user_id: int, weekday: int, start: str, end: str, ignore_id: Optional[int] = None):
    new = _span(weekday, start, end)
    for o in db.query(RotaEntry).filter(RotaEntry.user_id == user_id).all():
        if o.id != ignore_id and _overlaps(new, _span(o.weekday, o.start_time, o.end_time)):
            raise ApiError(409, "rota_slot_overlap", f"Overlaps another slot: {DAY_NAMES[o.weekday]} {o.start_time}-{o.end_time}.")


def list_week(db: Session, user_id: Optional[int], week_start: Optional[date]) -> dict:
    ws = _monday(week_start)
    q = db.query(RotaEntry).options(joinedload(RotaEntry.user))
    if user_id:
        q = q.filter(RotaEntry.user_id == user_id)
    entries = q.order_by(RotaEntry.weekday, RotaEntry.start_time, RotaEntry.id).all()
    warns = _warnings(db, entries, ws)
    return {"week_start": ws.isoformat(), "entries": [_row(e, warns.get(e.id)) for e in entries]}


def _list_one(db: Session, entry_id: int) -> dict:
    e = db.query(RotaEntry).options(joinedload(RotaEntry.user)).filter(RotaEntry.id == entry_id).first()
    return _row(e, _warnings(db, db.query(RotaEntry).options(joinedload(RotaEntry.user)).filter(RotaEntry.user_id == e.user_id).all(), _monday(None)).get(e.id))


def create_slot(db: Session, payload, request, current_user) -> dict:
    pg_serialize(db, "rota-write", "rota")  # check-then-write on a weekly grid: one writer at a time
    emp = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
    if not emp:
        raise ApiError(404, "employee_not_found", "Employee not found.")
    if payload.start_time == payload.end_time:
        raise ApiError(422, "rota_times_equal", "Start and end time are the same.")
    _check_overlap(db, emp.id, payload.weekday, payload.start_time, payload.end_time)
    e = RotaEntry(user_id=emp.id, weekday=payload.weekday, start_time=payload.start_time, end_time=payload.end_time,
                  note=payload.note.strip(), created_by=current_user.id)
    db.add(e)
    db.flush()
    log_audit(db, "ROTA_CREATED", "rota_entry", str(e.id), f"{emp.username}: {DAY_NAMES[e.weekday]} {e.start_time}-{e.end_time}.", user=current_user, request=request)
    db.commit()
    return _list_one(db, e.id)


def update_slot(db: Session, entry_id: int, payload, request, current_user) -> dict:
    pg_serialize(db, "rota-write", "rota")  # check-then-write on a weekly grid: one writer at a time
    e = db.query(RotaEntry).filter(RotaEntry.id == entry_id).first()
    if not e:
        raise ApiError(404, "rota_slot_not_found", "Slot not found.")
    weekday = e.weekday if payload.weekday is None else payload.weekday
    start = payload.start_time or e.start_time
    end = payload.end_time or e.end_time
    if start == end:
        raise ApiError(422, "rota_times_equal", "Start and end time are the same.")
    _check_overlap(db, e.user_id, weekday, start, end, ignore_id=e.id)
    old = f"{DAY_NAMES[e.weekday]} {e.start_time}-{e.end_time}"
    e.weekday, e.start_time, e.end_time = weekday, start, end
    if payload.note is not None:
        e.note = payload.note.strip()
    log_audit(db, "ROTA_UPDATED", "rota_entry", str(e.id), f"{old} -> {DAY_NAMES[weekday]} {start}-{end}.", user=current_user, request=request)
    db.commit()
    return _list_one(db, e.id)


def delete_slot(db: Session, entry_id: int, request, current_user) -> dict:
    e = db.query(RotaEntry).filter(RotaEntry.id == entry_id).first()
    if not e:
        raise ApiError(404, "rota_slot_not_found", "Slot not found.")
    log_audit(db, "ROTA_DELETED", "rota_entry", str(e.id), f"user {e.user_id}: {DAY_NAMES[e.weekday]} {e.start_time}-{e.end_time}.", user=current_user, request=request)
    db.delete(e)
    db.commit()
    return {"deleted": True}


def copy_slots(db: Session, payload, request, current_user) -> dict:
    """Employee to employee: `to_user_id` (their slots must not overlap, or pass replace=true to clear them first).
    Day to days: `from_weekday` + `to_weekdays` for the same employee (replace=true clears those target days first)."""
    pg_serialize(db, "rota-write", "rota")  # check-then-write on a weekly grid: one writer at a time
    src_user = db.query(User).filter(User.id == payload.from_user_id, User.is_active == True).first()  # noqa: E712
    if not src_user:
        raise ApiError(404, "employee_not_found", "Employee not found.")
    src = db.query(RotaEntry).filter(RotaEntry.user_id == src_user.id).all()
    if payload.to_user_id is not None:
        if payload.to_user_id == src_user.id or payload.from_weekday is not None:
            raise ApiError(422, "rota_copy_target_invalid", "Choose a different employee, or days of the same employee, not both.")
        target = db.query(User).filter(User.id == payload.to_user_id, User.is_active == True).first()  # noqa: E712
        if not target:
            raise ApiError(404, "employee_not_found", "Employee not found.")
        if not src:
            raise ApiError(422, "rota_nothing_to_copy", "Nothing to copy.")
        if payload.replace:
            db.query(RotaEntry).filter(RotaEntry.user_id == target.id).delete()
            db.flush()
        pairs = [(target.id, s.weekday, s) for s in src]
        label = f"{src_user.username} -> {target.username}"
    else:
        if payload.from_weekday is None or not payload.to_weekdays or any(not 0 <= d <= 6 for d in payload.to_weekdays):
            raise ApiError(422, "rota_copy_days_required", "Give from_weekday and to_weekdays.")
        day = [s for s in src if s.weekday == payload.from_weekday]
        if not day:
            raise ApiError(422, "rota_nothing_to_copy", "Nothing to copy.")
        targets = [d for d in dict.fromkeys(payload.to_weekdays) if d != payload.from_weekday]
        if payload.replace:
            db.query(RotaEntry).filter(RotaEntry.user_id == src_user.id, RotaEntry.weekday.in_(targets)).delete(synchronize_session=False)
            db.flush()
        pairs = [(src_user.id, d, s) for d in targets for s in day]
        label = f"{src_user.username}: {DAY_NAMES[payload.from_weekday]} -> {','.join(DAY_NAMES[d] for d in targets)}"
    made = 0
    for uid, wd, s in pairs:
        try:
            _check_overlap(db, uid, wd, s.start_time, s.end_time)
        except ApiError:
            db.rollback()
            raise ApiError(409, "rota_copy_overlap", f"Copy would overlap an existing slot on {DAY_NAMES[wd]}. Use replace to clear the target first.")
        db.add(RotaEntry(user_id=uid, weekday=wd, start_time=s.start_time, end_time=s.end_time, note=s.note, created_by=current_user.id))
        db.flush()
        made += 1
    log_audit(db, "ROTA_COPIED", "rota_entry", "", f"{label}: {made} slot(s), replace={payload.replace}.", user=current_user, request=request)
    db.commit()
    return {"copied": made}


def sync_weekly_off(db: Session, payload, request, current_user) -> dict:
    """rota_to_off: the employee's weekly day off becomes every weekday with no slot (needs at least one slot and one free day).
    off_to_rota: delete the slots that fall on the employee's current weekly day off."""
    pg_serialize(db, "rota-write", "rota")  # check-then-write on a weekly grid: one writer at a time
    emp = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
    if not emp:
        raise ApiError(404, "employee_not_found", "Employee not found.")
    slots = db.query(RotaEntry).filter(RotaEntry.user_id == emp.id).all()
    if payload.direction == "rota_to_off":
        worked = {s.weekday for s in slots}
        free = [d for d in range(7) if d not in worked]
        if not worked or not free:
            raise ApiError(422, "rota_sync_not_possible", "The rota needs at least one slot and at least one free day.")
        old = emp.weekly_off
        emp.weekly_off = ",".join(DAY_NAMES[d] for d in free)
        log_audit(db, "ROTA_SYNC_WEEKLY_OFF", "user", str(emp.id), f"{emp.username}: weekly off {old} -> {emp.weekly_off} (from rota).", user=current_user, request=request)
        db.commit()
        return {"weekly_off": emp.weekly_off, "removed": 0}
    off = _off_days(emp)
    gone = [s for s in slots if s.weekday in off]
    for s in gone:
        db.delete(s)
    log_audit(db, "ROTA_SYNC_WEEKLY_OFF", "user", str(emp.id), f"{emp.username}: removed {len(gone)} slot(s) on weekly off {emp.weekly_off}.", user=current_user, request=request)
    db.commit()
    return {"weekly_off": emp.weekly_off, "removed": len(gone)}
