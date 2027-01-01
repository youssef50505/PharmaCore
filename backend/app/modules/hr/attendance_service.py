"""Attendance: check-in/out toggle, listings, owner corrections and the auto-checkout sweep."""

from datetime import date, datetime, time, timedelta
from typing import Optional
import re
from sqlalchemy.orm import Session, joinedload
from app.modules.platform import alerts
from app.core import clock
from app.models import Attendance, Branch, Notification, SystemSetting, User
from app.core.monthcheck import check_year_month
from app.schemas import AttendanceCorrection
from app.core.security import log_audit
from app.core.errors import ApiError
from app.core.permissions import is_owner, permissions_for
from app.modules.hr.payroll_lock import assert_range_open


UNCLOSED_CAP_HOURS = 12  # same cap the payroll report uses for a forgotten check-out on a past day
OVERNIGHT_WINDOW_HOURS = 16  # an open check-in younger than this still belongs to the shift in progress


def forgotten_checkout_end(a: Attendance, schedule: Optional[str]) -> datetime:
    """Where a forgotten check-out on a past day is closed for the hours shown: the scheduled shift end, or 12 hours
    from the check-in when there is no schedule or the check-in is after its end (evening cover). The payroll report
    uses the same rule, so the list, the hours screen and the payslip agree."""
    from app.modules.hr.attendance_report_service import day_bounds, parse_schedule  # late import: the report imports this module

    cap = a.check_in + timedelta(hours=UNCLOSED_CAP_HOURS)
    sched = parse_schedule(schedule or "")
    sched_end = day_bounds(a.work_date, *sched)[1] if sched else None
    return min(sched_end, cap) if sched_end and sched_end > a.check_in else cap


def hours(a: Attendance) -> float:
    """Worked hours of one attendance record. An open record counts until now, except a forgotten
    check-out on a past day: it is capped at 12 hours, as in the payroll report, so the list and
    "my hours" never show days of work that nobody did."""
    if not a.check_in:
        return 0.0
    now = clock.now()
    if a.check_out:
        end = a.check_out
    elif a.work_date >= now.date():
        end = now
    else:
        end = min(now, forgotten_checkout_end(a, a.user.shift_schedule if a.user else ""))
    return round(max((end - a.check_in).total_seconds(), 0) / 3600, 2)


def attendance_row(a: Attendance) -> dict:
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
        "hours": hours(a),
        "open": bool(a.check_in and not a.check_out),
        "shift_name": a.shift_name,
        "status": a.status,
    }


AUTO_CHECKOUT_KEY = "attendance_auto_checkout"


AUTO_CHECKOUT_GRACE_KEY = "attendance_auto_checkout_grace_min"


SCHED_RE = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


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
        m = SCHED_RE.search(sched or "")
        if m:
            sh, sm, eh, em = (int(x) for x in m.groups())
            end_dt = datetime.combine(a.work_date, time(eh % 24, em))
            if eh * 60 + em <= sh * 60 + sm or eh == 24:  # overnight shift, or a 24:00 end, closes the next day
                end_dt += timedelta(days=1)
        else:
            end_dt = datetime.combine(a.work_date, time(23, 59))
        if end_dt <= a.check_in:
            # checked in after the scheduled end (evening cover): the schedule cannot bound this day, so
            # close at the same 12-hour cap the report and the list use instead of recording 0 hours
            end_dt = a.check_in + timedelta(hours=UNCLOSED_CAP_HOURS)
        if now < end_dt + timedelta(minutes=grace_min):
            continue  # still inside the shift or its grace period
        a.check_out = max(end_dt, a.check_in)  # never close before the check-in
        a.notes = ((a.notes + " ") if a.notes else "") + "(auto checkout)"
        log_audit(
            db,
            "ATTENDANCE_AUTO_CHECKOUT",
            "attendance",
            entity_id=str(a.id),
            details=f"Auto-closed forgotten check-in at shift end {end_dt.isoformat()}.",
            username="system",
        )
        # through _upsert with a key per attendance row: two forgotten days are two notes, the same row closed twice is
        # one, and a plain insert would hit the unread index on the second note of the same day (#2423)
        alerts._upsert(
            db, category="attendance", severity="warning", branch_id=a.branch_id,
            dedupe_key=f"attendance:auto_checkout:{a.id}",
            title_en="Automatic check-out", title_ar="انصراف تلقائي",
            message_en=f"{a.user.full_name_en if a.user else 'A staff member'} forgot to check out on {a.work_date.isoformat()}; the day was closed automatically at shift end.",
            message_ar=f"{a.user.full_name_ar if a.user else 'موظف'} نسي يسجل الانصراف يوم {a.work_date.isoformat()}؛ اليوم اتقفل تلقائيًا في نهاية الشفت.",
        )
        closed += 1
    if closed:
        db.commit()
    return closed


def list_attendance(limit: int, offset: int, db: Session, current_user: User):
    sweep_auto_checkout(db)
    q = db.query(Attendance).options(joinedload(Attendance.user), joinedload(Attendance.branch))
    if not is_owner(current_user):
        # "shift manager" was merged into pharmacist, so a role-name check never matches any more:
        # gate on the view_staff capability instead (role aliases and per-user overrides included),
        # which is also what opens the staff page this list feeds. Everyone else sees only his own hours.
        if permissions_for(current_user).get("view_staff") and current_user.branch_id:
            q = q.filter(Attendance.branch_id == current_user.branch_id)
        else:
            q = q.filter(Attendance.user_id == current_user.id)  # everyone else sees only his own hours
    total = q.count()  # the scoped full count; the page can be smaller than this
    rows = q.order_by(Attendance.work_date.desc(), Attendance.id.desc()).offset(offset).limit(limit).all()
    return [attendance_row(a) for a in rows], total


def my_attendance(month: Optional[str], db: Session, current_user: User):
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
    items = [attendance_row(a) for a in rows]
    open_now = next((i for i in items if i["open"]), None)
    return {
        "month": f"{y:04d}-{m:02d}",
        "total_hours": round(sum(i["hours"] for i in items), 2),
        "days_worked": len({i["work_date"] for i in items}),
        "checked_in_now": bool(open_now),
        "records": items,
    }


def toggle_my_attendance(db: Session, current_user: User):
    from app.modules.auth.sessions import shared_mode_on
    if shared_mode_on(db):
        raise ApiError(409, "attendance_managed_by_sessions", "attendance_managed_by_sessions")
    today = clock.today()
    rec = (
        db.query(Attendance)
        .filter(Attendance.user_id == current_user.id, Attendance.work_date == today)
        .first()
    )
    now = clock.now()
    if not rec:
        # A night shift: yesterday's record is still open, so this tap is the check-out, not a new check-in.
        overnight = (
            db.query(Attendance)
            .filter(Attendance.user_id == current_user.id, Attendance.work_date == today - timedelta(days=1),
                    Attendance.check_in.isnot(None), Attendance.check_out.is_(None),
                    Attendance.check_in >= now - timedelta(hours=OVERNIGHT_WINDOW_HOURS))
            .order_by(Attendance.id.desc()).first()
        )
        if overnight is not None:
            assert_range_open(db, overnight.work_date, overnight.work_date)
            overnight.check_out = now
            log_audit(db, "ATTENDANCE_CHECKED_OUT", "user", str(current_user.id),
                      f"{current_user.username} checked_out at {now:%H:%M} (night shift from {overnight.work_date})", user=current_user)
            db.commit()
            return {"action": "checked_out", "timestamp": now.isoformat()}
        assert_range_open(db, today, today)
        branch_id = current_user.branch_id
        if not branch_id:
            row = db.query(Branch.id).first()
            if not row:
                raise ApiError(400, "branch_missing", "No branch exists yet. Ask the owner to create a branch first.")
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
        assert_range_open(db, rec.work_date, rec.work_date)
        rec.check_out = now
        action = "checked_out"
    else:
        assert_range_open(db, rec.work_date, rec.work_date)
        rec.check_out = None
        action = "reopened"
    log_audit(db, f"ATTENDANCE_{action.upper()}", "user", str(current_user.id),
              f"{current_user.username} {action} at {now:%H:%M}", user=current_user)
    db.commit()
    return {"action": action, "timestamp": now.isoformat()}


def correct_attendance(attendance_id: int, payload: AttendanceCorrection, db: Session, current_user: User):
    a = db.query(Attendance).options(joinedload(Attendance.user), joinedload(Attendance.branch)).filter(Attendance.id == attendance_id).first()
    if not a:
        raise ApiError(404, "attendance_not_found", "Attendance record not found.")
    if (a.source or "manual") == "session":
        # Session rows are rebuilt from work_sessions by sync_attendance; editing them here
        # would be overwritten. Correct the session itself instead.
        raise ApiError(409, "attendance_managed_by_sessions", "attendance_managed_by_sessions: this row is mirrored from a work session. Correct the session instead (POST /api/sessions/{id}/correct).")
    if not is_owner(current_user) and a.branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "You can only correct attendance in your own branch.")
    assert_range_open(db, a.work_date, a.work_date)
    new_in = clock.to_local_naive(payload.check_in) if payload.check_in is not None else a.check_in
    new_out = clock.to_local_naive(payload.check_out) if payload.check_out is not None else a.check_out
    if new_in is None:
        raise ApiError(400, "check_in_required", "A check-in time is required.")
    now = clock.now()
    if new_in > now or (new_out and new_out > now + timedelta(minutes=5)):
        raise ApiError(400, "attendance_time_future", "Attendance times cannot be in the future.")
    if new_out and new_out <= new_in:
        raise ApiError(400, "check_out_before_check_in", "Check-out must be after check-in.")
    day_start = datetime.combine(a.work_date, datetime.min.time())
    latest = day_start + timedelta(hours=36)
    if not (day_start - timedelta(hours=12) <= new_in <= latest) or (new_out and new_out > latest):
        raise ApiError(400, "attendance_day_mismatch", "Times must belong to the record's day (night shifts may end the next morning).")
    old = f"{a.check_in} -> {a.check_out}"
    a.check_in, a.check_out = new_in, new_out
    log_audit(db, "ATTENDANCE_CORRECTED", "attendance", str(a.id), f"user {a.user_id} {a.work_date}: {old} -> {new_in} -> {new_out}", user=current_user)
    db.commit()
    return attendance_row(a)
