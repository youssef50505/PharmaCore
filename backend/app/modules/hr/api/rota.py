"""Weekly shift rota per employee. The owner edits it; every employee can read their own slots.
Two slots of one employee must not overlap (409). Softer problems come back as warnings:
a slot on the employee's weekly day off, a slot on a day of approved leave (for the week asked),
and a week with more hours than the limit."""
import calendar
from datetime import date, datetime, time, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from app.core.monthcheck import check_year_month
from app.core.database import WRITE_LOCK, get_db
from app.shared.dedupe import pg_serialize
from app.models import Attendance, Leave, RotaEntry, User
from app.modules.hr.session_hours import _union_seconds
from app.core.security import get_current_user, log_audit, require_roles
from app.core import clock

router = APIRouter()
owner_only = require_roles(["admin"])
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WEEK_MINUTES = 7 * 1440
MAX_WEEK_HOURS = 60
TIME_RE = r"^([01]\d|2[0-3]):[0-5]\d$"


class RotaIn(BaseModel):
    user_id: int
    weekday: int = Field(ge=0, le=6)
    start_time: str = Field(pattern=TIME_RE)
    end_time: str = Field(pattern=TIME_RE)
    note: str = Field(default="", max_length=120)


class RotaPatch(BaseModel):
    weekday: Optional[int] = Field(default=None, ge=0, le=6)
    start_time: Optional[str] = Field(default=None, pattern=TIME_RE)
    end_time: Optional[str] = Field(default=None, pattern=TIME_RE)
    note: Optional[str] = Field(default=None, max_length=120)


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
            out[e.id].append({"code": "week_hours", "message_ar": f"إجمالي ساعات الأسبوع {hours[e.user_id]:.0f} ساعة (أكثر من {MAX_WEEK_HOURS})",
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
            raise HTTPException(status_code=409, detail=f"Overlaps another slot: {DAY_NAMES[o.weekday]} {o.start_time}-{o.end_time}.")


def _list(db: Session, user_id: Optional[int], week_start: Optional[date]) -> dict:
    ws = _monday(week_start)
    q = db.query(RotaEntry).options(joinedload(RotaEntry.user))
    if user_id:
        q = q.filter(RotaEntry.user_id == user_id)
    entries = q.order_by(RotaEntry.weekday, RotaEntry.start_time, RotaEntry.id).all()
    warns = _warnings(db, entries, ws)
    return {"week_start": ws.isoformat(), "entries": [_row(e, warns.get(e.id)) for e in entries]}


@router.get("/api/rota")
def list_rota(user_id: Optional[int] = Query(default=None), week_start: Optional[date] = Query(default=None),
              db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    return _list(db, user_id, week_start)


@router.get("/api/rota/mine")
def my_rota(week_start: Optional[date] = Query(default=None), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _list(db, current_user.id, week_start)


@router.post("/api/rota")
def create_slot(payload: RotaIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        pg_serialize(db, "rota-write")  # check-then-write on a weekly grid: one writer at a time
        emp = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
        if not emp:
            raise HTTPException(status_code=404, detail="Employee not found.")
        if payload.start_time == payload.end_time:
            raise HTTPException(status_code=422, detail="Start and end time are the same.")
        _check_overlap(db, emp.id, payload.weekday, payload.start_time, payload.end_time)
        e = RotaEntry(user_id=emp.id, weekday=payload.weekday, start_time=payload.start_time, end_time=payload.end_time,
                      note=payload.note.strip(), created_by=current_user.id)
        db.add(e)
        db.flush()
        log_audit(db, "ROTA_CREATED", "rota_entry", str(e.id), f"{emp.username}: {DAY_NAMES[e.weekday]} {e.start_time}-{e.end_time}.", user=current_user, request=request)
        db.commit()
        return _list_one(db, e.id)


def _list_one(db: Session, entry_id: int) -> dict:
    e = db.query(RotaEntry).options(joinedload(RotaEntry.user)).filter(RotaEntry.id == entry_id).first()
    return _row(e, _warnings(db, db.query(RotaEntry).options(joinedload(RotaEntry.user)).filter(RotaEntry.user_id == e.user_id).all(), _monday(None)).get(e.id))


@router.put("/api/rota/{entry_id}")
def update_slot(entry_id: int, payload: RotaPatch, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        pg_serialize(db, "rota-write")  # check-then-write on a weekly grid: one writer at a time
        e = db.query(RotaEntry).filter(RotaEntry.id == entry_id).first()
        if not e:
            raise HTTPException(status_code=404, detail="Slot not found.")
        weekday = e.weekday if payload.weekday is None else payload.weekday
        start = payload.start_time or e.start_time
        end = payload.end_time or e.end_time
        if start == end:
            raise HTTPException(status_code=422, detail="Start and end time are the same.")
        _check_overlap(db, e.user_id, weekday, start, end, ignore_id=e.id)
        old = f"{DAY_NAMES[e.weekday]} {e.start_time}-{e.end_time}"
        e.weekday, e.start_time, e.end_time = weekday, start, end
        if payload.note is not None:
            e.note = payload.note.strip()
        log_audit(db, "ROTA_UPDATED", "rota_entry", str(e.id), f"{old} -> {DAY_NAMES[weekday]} {start}-{end}.", user=current_user, request=request)
        db.commit()
        return _list_one(db, e.id)


@router.delete("/api/rota/{entry_id}")
def delete_slot(entry_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    e = db.query(RotaEntry).filter(RotaEntry.id == entry_id).first()
    if not e:
        raise HTTPException(status_code=404, detail="Slot not found.")
    log_audit(db, "ROTA_DELETED", "rota_entry", str(e.id), f"user {e.user_id}: {DAY_NAMES[e.weekday]} {e.start_time}-{e.end_time}.", user=current_user, request=request)
    db.delete(e)
    db.commit()
    return {"deleted": True}


class CopyIn(BaseModel):
    # copy one employee's whole week to another employee, or one day of an employee to other days
    from_user_id: int
    to_user_id: Optional[int] = None
    from_weekday: Optional[int] = Field(default=None, ge=0, le=6)
    to_weekdays: list[int] = Field(default_factory=list, max_length=6)
    replace: bool = False


@router.post("/api/rota/copy")
def copy_slots(payload: CopyIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """Employee to employee: `to_user_id` (their slots must not overlap, or pass replace=true to clear them first).
    Day to days: `from_weekday` + `to_weekdays` for the same employee (replace=true clears those target days first)."""
    with WRITE_LOCK:
        pg_serialize(db, "rota-write")  # check-then-write on a weekly grid: one writer at a time
        src_user = db.query(User).filter(User.id == payload.from_user_id, User.is_active == True).first()  # noqa: E712
        if not src_user:
            raise HTTPException(status_code=404, detail="Employee not found.")
        src = db.query(RotaEntry).filter(RotaEntry.user_id == src_user.id).all()
        if payload.to_user_id is not None:
            if payload.to_user_id == src_user.id or payload.from_weekday is not None:
                raise HTTPException(status_code=422, detail="Choose a different employee, or days of the same employee, not both.")
            target = db.query(User).filter(User.id == payload.to_user_id, User.is_active == True).first()  # noqa: E712
            if not target:
                raise HTTPException(status_code=404, detail="Employee not found.")
            if not src:
                raise HTTPException(status_code=422, detail="Nothing to copy.")
            if payload.replace:
                db.query(RotaEntry).filter(RotaEntry.user_id == target.id).delete()
                db.flush()
            pairs = [(target.id, s.weekday, s) for s in src]
            label = f"{src_user.username} -> {target.username}"
        else:
            if payload.from_weekday is None or not payload.to_weekdays or any(not 0 <= d <= 6 for d in payload.to_weekdays):
                raise HTTPException(status_code=422, detail="Give from_weekday and to_weekdays.")
            day = [s for s in src if s.weekday == payload.from_weekday]
            if not day:
                raise HTTPException(status_code=422, detail="Nothing to copy.")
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
            except HTTPException:
                db.rollback()
                raise HTTPException(status_code=409, detail=f"Copy would overlap an existing slot on {DAY_NAMES[wd]}. Use replace to clear the target first.")
            db.add(RotaEntry(user_id=uid, weekday=wd, start_time=s.start_time, end_time=s.end_time, note=s.note, created_by=current_user.id))
            db.flush()
            made += 1
        log_audit(db, "ROTA_COPIED", "rota_entry", "", f"{label}: {made} slot(s), replace={payload.replace}.", user=current_user, request=request)
        db.commit()
        return {"copied": made}


class SyncIn(BaseModel):
    user_id: int
    direction: str = Field(pattern="^(rota_to_off|off_to_rota)$")


@router.post("/api/rota/sync-weekly-off")
def sync_weekly_off(payload: SyncIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """rota_to_off: the employee's weekly day off becomes every weekday with no slot (needs at least one slot and one free day).
    off_to_rota: delete the slots that fall on the employee's current weekly day off."""
    with WRITE_LOCK:
        pg_serialize(db, "rota-write")  # check-then-write on a weekly grid: one writer at a time
        emp = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
        if not emp:
            raise HTTPException(status_code=404, detail="Employee not found.")
        slots = db.query(RotaEntry).filter(RotaEntry.user_id == emp.id).all()
        if payload.direction == "rota_to_off":
            worked = {s.weekday for s in slots}
            free = [d for d in range(7) if d not in worked]
            if not worked or not free:
                raise HTTPException(status_code=422, detail="The rota needs at least one slot and at least one free day.")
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
                end = a.check_out or (now if d >= today else a.check_in + timedelta(hours=12))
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


@router.get("/api/rota/compare")
def compare_with_actual(month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"), grace: int = Query(default=10, ge=0, le=120),
                        db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    return compare_rows(db, month, grace)
