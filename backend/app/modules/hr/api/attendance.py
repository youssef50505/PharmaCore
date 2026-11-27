"""Attendance: my hours, check in and out, corrections, the auto check-out sweep."""
from datetime import date, datetime, time, timedelta
from typing import Optional
import re
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.database import get_db
from app.models import Attendance, Branch, Notification, SystemSetting, User
from app.core.monthcheck import check_year_month
from app.schemas import AttendanceCorrection
from app.core.security import get_current_user, log_audit, require_capability

router = APIRouter()


def _hours(a: Attendance) -> float:
    """Worked hours of one attendance record. An open record counts until now."""
    if not a.check_in:
        return 0.0
    end = a.check_out or clock.now()
    return round(max((end - a.check_in).total_seconds(), 0) / 3600, 2)


def _attendance_row(a: Attendance) -> dict:
    return {
        "id": a.id,
        "user_id": a.user_id,
        "user_name_en": a.user.full_name_en if a.user else "",
        "user_name_ar": a.user.full_name_ar if a.user else "",
        "role": a.user.role if a.user else "",
        "branch_name_en": a.branch.name_en if a.branch else "",
        "work_date": a.work_date.isoformat(),
        "check_in": a.check_in.isoformat() if a.check_in else None,
        "check_out": a.check_out.isoformat() if a.check_out else None,
        "hours": _hours(a),
        "open": bool(a.check_in and not a.check_out),
        "shift_name": a.shift_name,
        "status": a.status,
    }


AUTO_CHECKOUT_KEY = "attendance_auto_checkout"
AUTO_CHECKOUT_GRACE_KEY = "attendance_auto_checkout_grace_min"
_SCHED_RE = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


def sweep_auto_checkout(db: Session) -> int:
    """Close forgotten open attendance records at shift end (opt-in setting). Returns how many were closed."""
    enabled = db.query(SystemSetting).filter(SystemSetting.key == AUTO_CHECKOUT_KEY).first()
    if not enabled or enabled.value.strip().lower() not in ("1", "true", "yes", "on"):
        return 0
    grace_row = db.query(SystemSetting).filter(SystemSetting.key == AUTO_CHECKOUT_GRACE_KEY).first()
    try:
        grace_min = max(0, int(grace_row.value)) if grace_row else 120
    except ValueError:
        grace_min = 120
    now = clock.now()
    open_rows = (
        db.query(Attendance)
        .options(joinedload(Attendance.user))
        .filter(Attendance.check_in.isnot(None), Attendance.check_out.is_(None))
        .all()
    )
    closed = 0
    for a in open_rows:
        sched = a.user.shift_schedule if a.user else ""
        m = _SCHED_RE.search(sched or "")
        if m:
            sh, sm, eh, em = (int(x) for x in m.groups())
            end_dt = datetime.combine(a.work_date, time(eh % 24, em))
            if eh * 60 + em <= sh * 60 + sm:  # overnight shift ends the next day
                end_dt += timedelta(days=1)
        else:
            end_dt = datetime.combine(a.work_date, time(23, 59))
        if now < end_dt + timedelta(minutes=grace_min):
            continue  # still inside the shift or its grace period
        a.check_out = end_dt
        a.notes = ((a.notes + " ") if a.notes else "") + "(auto checkout)"
        log_audit(
            db,
            "ATTENDANCE_AUTO_CHECKOUT",
            "attendance",
            entity_id=str(a.id),
            details=f"Auto-closed forgotten check-in at shift end {end_dt.isoformat()}.",
            username="system",
        )
        db.add(
            Notification(
                title_en="Automatic check-out",
                title_ar="انصراف تلقائي",
                message_en=f"{a.user.full_name_en if a.user else 'A staff member'} forgot to check out on {a.work_date.isoformat()}; the day was closed automatically at shift end.",
                message_ar=f"{a.user.full_name_ar if a.user else 'موظف'} نسي يسجل الانصراف يوم {a.work_date.isoformat()}؛ اليوم اتقفل تلقائيًا في نهاية الشفت.",
                category="attendance",
                severity="warning",
                branch_id=a.branch_id,
            )
        )
        closed += 1
    if closed:
        db.commit()
    return closed


@router.get("/api/attendance")
def list_attendance(
    limit: int = Query(default=60, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sweep_auto_checkout(db)
    q = db.query(Attendance).options(joinedload(Attendance.user), joinedload(Attendance.branch))
    if current_user.role != "admin":
        if current_user.role == "shift_manager" and current_user.branch_id:
            q = q.filter(Attendance.branch_id == current_user.branch_id)
        else:
            q = q.filter(Attendance.user_id == current_user.id)  # everyone else sees only his own hours
    rows = q.order_by(Attendance.work_date.desc(), Attendance.id.desc()).offset(offset).limit(limit).all()
    return [_attendance_row(a) for a in rows]


@router.get("/api/attendance/me")
def my_attendance(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """My own hours for a month (default: this month). Every role can read this, nothing else."""
    today = clock.today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    check_year_month(y, m)
    start = date(y, m, 1)
    end = date(y + (m == 12), (m % 12) + 1, 1)
    rows = (
        db.query(Attendance)
        .options(joinedload(Attendance.user), joinedload(Attendance.branch))
        .filter(Attendance.user_id == current_user.id, Attendance.work_date >= start, Attendance.work_date < end)
        .order_by(Attendance.work_date.desc(), Attendance.id.desc())
        .all()
    )
    items = [_attendance_row(a) for a in rows]
    open_now = next((i for i in items if i["open"]), None)
    return {
        "month": f"{y:04d}-{m:02d}",
        "total_hours": round(sum(i["hours"] for i in items), 2),
        "days_worked": len({i["work_date"] for i in items}),
        "checked_in_now": bool(open_now),
        "records": items,
    }


@router.post("/api/attendance/toggle")
def toggle_my_attendance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.modules.auth.sessions import shared_mode_on
    if shared_mode_on(db):
        raise HTTPException(status_code=409, detail="attendance_managed_by_sessions")
    today = clock.today()
    rec = (
        db.query(Attendance)
        .filter(Attendance.user_id == current_user.id, Attendance.work_date == today)
        .first()
    )
    now = clock.now()
    if not rec:
        branch_id = current_user.branch_id
        if not branch_id:
            row = db.query(Branch.id).first()
            if not row:
                raise HTTPException(status_code=400, detail="No branch exists yet. Ask the owner to create a branch first.")
            branch_id = row[0]
        rec = Attendance(
            user_id=current_user.id,
            branch_id=branch_id,
            work_date=today,
            check_in=now,
            shift_name="Active Shift",
            status="present",
        )
        db.add(rec)
        action = "checked_in"
    elif not rec.check_out:
        rec.check_out = now
        action = "checked_out"
    else:
        rec.check_out = None
        action = "reopened"
    log_audit(db, f"ATTENDANCE_{action.upper()}", "user", str(current_user.id),
              f"{current_user.username} {action} at {now:%H:%M}", user=current_user)
    db.commit()
    return {"action": action, "timestamp": now.isoformat()}


@router.put("/api/attendance/{attendance_id}")
def correct_attendance(
    attendance_id: int,
    payload: AttendanceCorrection,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("manage_staff")),
):
    """Fix a recorded attendance row (e.g. a forgotten checkout). Every correction is audit logged."""
    a = db.query(Attendance).options(joinedload(Attendance.user), joinedload(Attendance.branch)).filter(Attendance.id == attendance_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Attendance record not found.")
    if (a.source or "manual") == "session":
        # Session rows are rebuilt from work_sessions by sync_attendance; editing them here
        # would be overwritten. Correct the session itself instead.
        raise HTTPException(status_code=409, detail="attendance_managed_by_sessions: this row is mirrored from a work session. Correct the session instead (POST /api/sessions/{id}/correct).")
    if current_user.role != "admin" and a.branch_id != current_user.branch_id:
        raise HTTPException(status_code=403, detail="You can only correct attendance in your own branch.")
    new_in = clock.to_local_naive(payload.check_in) if payload.check_in is not None else a.check_in
    new_out = clock.to_local_naive(payload.check_out) if payload.check_out is not None else a.check_out
    if new_in is None:
        raise HTTPException(status_code=400, detail="A check-in time is required.")
    now = clock.now()
    if new_in > now or (new_out and new_out > now + timedelta(minutes=5)):
        raise HTTPException(status_code=400, detail="Attendance times cannot be in the future.")
    if new_out and new_out <= new_in:
        raise HTTPException(status_code=400, detail="Check-out must be after check-in.")
    day_start = datetime.combine(a.work_date, datetime.min.time())
    latest = day_start + timedelta(hours=36)
    if not (day_start - timedelta(hours=12) <= new_in <= latest) or (new_out and new_out > latest):
        raise HTTPException(status_code=400, detail="Times must belong to the record's day (night shifts may end the next morning).")
    old = f"{a.check_in} -> {a.check_out}"
    a.check_in, a.check_out = new_in, new_out
    log_audit(db, "ATTENDANCE_CORRECTED", "attendance", str(a.id), f"user {a.user_id} {a.work_date}: {old} -> {new_in} -> {new_out}", user=current_user)
    db.commit()
    return _attendance_row(a)
