"""Weekly shift rota per employee. The owner edits it; every employee can read their own slots.
Two slots of one employee must not overlap (409). Softer problems come back as warnings:
a slot on the employee's weekly day off, a slot on a day of approved leave (for the week asked),
and a week with more hours than the limit."""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from ..database import get_db
from ..models import Leave, RotaEntry, User
from ..security import get_current_user, log_audit, require_roles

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
    d = d or date.today()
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
