"""Attendance report: lateness, early leave, overtime and absence from each employee's scheduled shift.

The schedule is the text on the employee, e.g. "Morning (09:00 - 17:00)". Employees without a readable time range
are reported with hours only (no lateness, overtime or absence), so nothing is guessed.
The weekly day off is per employee (User.weekly_off, default Friday). Grace period is 10 minutes (query parameter `grace`).
A check-in left open on a past day is capped at the scheduled shift end (or 12 hours without a schedule) and flagged
in unclosed_days, instead of silently counting hours until now.
"""
import calendar
import math
import re
from datetime import date, datetime, time, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from pydantic import BaseModel, Field
from app.core.monthcheck import check_year_month
from app.core.database import WRITE_LOCK, get_db
from app.core.permissions import has_role
from app.models import (
    Attendance,
    Leave,
    PayrollBonus,
    PayrollMonthLock,
    Sale,
    SystemSetting,
    User,
    WorkSession,
)
from app.schemas import PayrollBonusIn
from app.core.security import get_current_user, log_audit, require_roles
from app.modules.hr.session_hours import _union_seconds
from app.core import clock
from app.modules.hr.api.attendance import sweep_auto_checkout

router = APIRouter()
DEFAULT_WEEKLY_OFF = {4}  # Python weekday(): Friday
DAY_NUMBERS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}
UNCLOSED_CAP_HOURS = 12
_RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*[-\u2013to]+\s*(\d{1,2}):(\d{2})")


def parse_weekly_off(text: str) -> set[int]:
    """Employee's weekly day(s) off as Python weekday numbers; default Friday."""
    days = {DAY_NUMBERS[p.strip().lower()] for p in (text or "").split(",") if p.strip().lower() in DAY_NUMBERS}
    return days or DEFAULT_WEEKLY_OFF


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


PAYROLL_DIVISOR_KEY = "payroll_hours_divisor"      # salary / this = hourly rate (default 208)
OT_DAY_KEY = "overtime_multiplier_day"             # default daytime overtime multiplier
OT_NIGHT_KEY = "overtime_multiplier_night"         # default night-time overtime multiplier


def _setting_float(db, key, default, lo=None, hi=None):
    """A stored number, or the default when it is missing, not a finite number, or outside [lo, hi].
    Pay settings are free text in the database, so a bad value must never turn into NaN or negative pay."""
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    try:
        v = float(row.value) if row is not None and row.value != "" else default
    except ValueError:
        return default
    if not math.isfinite(v) or (lo is not None and v < lo) or (hi is not None and v > hi):
        return default
    return v


def _pay_block(db, u: User, hours: float) -> dict:
    """Pay for the month: hourly = salary / divisor; hours past the employee's own
    overtime limit are paid at his multiplier (or the day/night default)."""
    divisor = _setting_float(db, PAYROLL_DIVISOR_KEY, 208.0, lo=1, hi=744)
    sched = parse_schedule(u.shift_schedule)
    night = bool(sched and sched[0].hour >= 12)  # shifts starting at noon or later count as night
    default_mult = _setting_float(db, OT_NIGHT_KEY if night else OT_DAY_KEY, 1.7 if night else 1.35, lo=1, hi=10)
    mult = u.overtime_multiplier if u.overtime_multiplier else default_mult
    hourly = (u.salary or 0.0) / divisor
    limit = u.overtime_limit_hours
    ot_hours = max(0.0, hours - limit) if limit else 0.0
    regular_hours = hours - ot_hours
    regular_pay = round(hourly * regular_hours, 2)
    overtime_pay = round(hourly * mult * ot_hours, 2)
    return {
        "salary": round(u.salary or 0.0, 2),
        "hourly_rate": round(hourly, 2),
        "overtime_limit_hours": limit,
        "overtime_multiplier": mult,
        "overtime_paid_hours": round(ot_hours, 2),
        "regular_pay": regular_pay,
        "overtime_pay": overtime_pay,
        # the total is the sum of the printed (rounded) lines, so a payslip always adds up
        "total_pay": round(regular_pay + overtime_pay, 2),
    }


def build_report(db: Session, current_user: User, month: Optional[str], branch_id: Optional[int], grace: int) -> dict:
    """The attendance report computation, shared by the API endpoint and the payroll export."""
    today = clock.today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    check_year_month(y, m)
    first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    now = clock.now()

    uq = db.query(User).filter(User.is_active == True)  # noqa: E712
    if current_user.role != "admin" and current_user.branch_id:
        uq = uq.filter(User.branch_id == current_user.branch_id)
    elif branch_id:
        uq = uq.filter(User.branch_id == branch_id)
    users = uq.order_by(User.id).all()

    recs = db.query(Attendance).filter(Attendance.work_date >= first, Attendance.work_date <= last,
                                       Attendance.user_id.in_([u.id for u in users] or [0])).all()
    leaves = db.query(Leave).filter(Leave.date_from <= last, Leave.date_to >= first,
                                    Leave.user_id.in_([u.id for u in users] or [0])).all()
    leave_days_by_user: dict[int, dict] = {}
    permission_hours_by_user: dict[int, dict] = {}
    for l in leaves:
        d = max(l.date_from, first)
        while d <= min(l.date_to, last):
            leave_days_by_user.setdefault(l.user_id, {})[d] = l.kind
            if l.kind == "permission" and l.hours:
                permission_hours_by_user.setdefault(l.user_id, {})[d] = float(l.hours)
            d += timedelta(days=1)
    by_user: dict[int, dict[date, list[Attendance]]] = {}
    for a in recs:
        by_user.setdefault(a.user_id, {}).setdefault(a.work_date, []).append(a)

    review_by_user: dict[int, int] = {}
    for ws in db.query(WorkSession).filter(WorkSession.needs_review == True, WorkSession.started_at >= datetime.combine(first, time.min), WorkSession.started_at < datetime.combine(last + timedelta(days=1), time.min)).all():  # noqa: E712
        review_by_user[ws.user_id] = review_by_user.get(ws.user_id, 0) + 1

    month_key = f"{y:04d}-{m:02d}"
    sales_by_user = dict(
        db.query(Sale.cashier_id, func.coalesce(func.sum(Sale.total_amount), 0.0))
        .filter(Sale.status == "completed", Sale.created_at >= datetime.combine(first, time(0, 0)),
                Sale.created_at < datetime.combine(last, time(0, 0)) + timedelta(days=1))
        .group_by(Sale.cashier_id)
        .all()
    ) if current_user.role == "admin" else {}
    bonuses = {
        b.user_id: b
        for b in db.query(PayrollBonus).filter(PayrollBonus.month == month_key).all()
    } if current_user.role == "admin" else {}

    def _extras(uid: int) -> dict:
        b = bonuses.get(uid)
        return {
            "month_sales": round(float(sales_by_user.get(uid, 0.0)), 2),
            "bonus_amount": round(b.amount, 2) if b else 0.0,
            "bonus_note": b.note if b else "",
        }

    out = []
    for u in users:
        sched = parse_schedule(u.shift_schedule)
        weekly_off = parse_weekly_off(u.weekly_off)
        days = by_user.get(u.id, {})
        late_days, early_days, absent_days, overtime_days, unclosed_days = [], [], [], [], []
        user_leave_days = leave_days_by_user.get(u.id, {})
        # full-day leave (vacation/sick/unpaid) skips the day; a permission is partial-day and does not
        leave_list = [{"date": d.isoformat(), "kind": k} for d, k in sorted(user_leave_days.items())
                      if d.weekday() not in weekly_off and k != "permission"]
        permission_list = [{"date": d.isoformat(), "hours": h} for d, h in sorted(permission_hours_by_user.get(u.id, {}).items())]
        late_min = early_min = overtime_min = 0
        hours = 0.0
        session_hours = manual_hours = 0.0
        for d, rows in days.items():
            sched_end = _day_bounds(d, *sched)[1] if sched else None
            spans, sess_spans, man_spans = [], [], []
            for a in rows:
                if not a.check_in:
                    continue
                if a.check_out:
                    end = a.check_out
                elif d >= today:
                    end = now  # still at work today
                else:
                    # forgotten checkout on a past day: cap instead of counting hours until now
                    cap = a.check_in + timedelta(hours=UNCLOSED_CAP_HOURS)
                    end = min(sched_end, cap) if sched_end else cap
                    if d.isoformat() not in unclosed_days:
                        unclosed_days.append(d.isoformat())
                if end > a.check_in:
                    spans.append((a.check_in, end))
                    (sess_spans if a.source == "session" else man_spans).append((a.check_in, end))
            # union per day: a manual check-in overlapping a session is counted once, not twice
            hours += _union_seconds(spans) / 3600
            session_hours += _union_seconds(sess_spans) / 3600
            manual_hours += _union_seconds(man_spans) / 3600
        if sched:
            created = u.created_at.date() if u.created_at else first
            d = first
            while d <= last:
                if d.weekday() not in weekly_off and d >= created:
                    if d in user_leave_days and user_leave_days[d] != "permission":  # approved full-day leave is not an absence
                        d += timedelta(days=1)
                        continue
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
                            last_out = max(outs)
                            early = int((e - last_out).total_seconds() // 60)
                            if early > grace:
                                early_days.append({"date": d.isoformat(), "minutes": early})
                                early_min += early
                            overtime = int((last_out - e).total_seconds() // 60)
                            if overtime > grace:
                                overtime_days.append({"date": d.isoformat(), "minutes": overtime})
                                overtime_min += overtime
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
            "session_hours": round(session_hours, 2),
            "manual_hours": round(manual_hours, 2),
            "needs_review_count": review_by_user.get(u.id, 0),
            "late_count": len(late_days),
            "late_minutes": late_min,
            "late_days": late_days,
            "early_leave_count": len(early_days),
            "early_leave_minutes": early_min,
            "early_days": early_days,
            "absent_count": len(absent_days),
            "absent_days": absent_days,
            "overtime_count": len(overtime_days),
            "overtime_minutes": overtime_min,
            "overtime_days": overtime_days,
            "unclosed_days": unclosed_days,
            "weekly_off": u.weekly_off or "Friday",
            "leave_count": len(leave_list),
            "leave_days": leave_list,
            "permission_count": len(permission_list),
            "permission_hours": round(sum(p["hours"] for p in permission_list), 2),
            "permission_days": permission_list,
            **(_pay_block(db, u, hours) if current_user.role == "admin" else {}),
            **(_extras(u.id) if current_user.role == "admin" else {}),
        })
    if current_user.role == "admin" and out:
        from app.modules.hr.api.advances import month_deductions  # owner only: advances are never shown to a shift manager
        ded = month_deductions(db, [e["user_id"] for e in out], f"{y:04d}-{m:02d}")
        for e in out:
            d = ded[e["user_id"]]
            e["advance_deduction"] = float(d["deduction"])
            e["advance_outstanding"] = float(d["outstanding"])
            e["advance_lines"] = d["lines"]
            if "total_pay" in e:
                e["pay_after_advances"] = round(e["total_pay"] - float(d["deduction"]), 2)
                e["net_pay"] = round(e["total_pay"] + float(e.get("bonus_amount", 0)) - float(d["deduction"]), 2)
        from app.modules.hr.api.rota import compare_rows  # owner only: scheduled-vs-actual from the weekly rota
        rota = {r["user_id"]: r for r in compare_rows(db, f"{y:04d}-{m:02d}", grace)["employees"]}
        for e in out:
            r = rota.get(e["user_id"])
            e["rota_scheduled_hours"] = r["scheduled_so_far"] if r else None
            e["rota_difference"] = r["difference"] if r else None
            e["rota_late_count"] = r["late_count"] if r else None
            e["rota_absent_count"] = r["absent_count"] if r else None
    return {"month": f"{y:04d}-{m:02d}", "grace_minutes": grace, "employees": out}


@router.get("/api/attendance/report")
def attendance_report(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    branch_id: Optional[int] = Query(default=None),
    grace: int = Query(default=10, ge=0, le=120),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not has_role(current_user, "admin", "shift_manager"):
        raise HTTPException(status_code=403, detail="Not allowed.")
    sweep_auto_checkout(db)
    return build_report(db, current_user, month, branch_id, grace)


@router.put("/api/payroll/bonus")
def set_payroll_bonus(
    payload: PayrollBonusIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """The owner's manual monthly bonus for an employee (optional, reviewed at month end)."""
    if db.get(PayrollMonthLock, payload.month):
        raise HTTPException(status_code=409, detail="payroll_month_locked")
    u = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
    if not u:
        raise HTTPException(status_code=404, detail="Employee not found.")
    b = (
        db.query(PayrollBonus)
        .filter(PayrollBonus.user_id == payload.user_id, PayrollBonus.month == payload.month)
        .first()
    )
    if b:
        old = b.amount
        b.amount = payload.amount
        b.note = payload.note
        b.created_by = current_user.id
        action_details = f"Bonus {payload.month} for {u.username}: {old} -> {payload.amount}"
    else:
        b = PayrollBonus(user_id=payload.user_id, month=payload.month, amount=payload.amount,
                         note=payload.note, created_by=current_user.id)
        db.add(b)
        action_details = f"Bonus {payload.month} for {u.username}: {payload.amount}"
    if payload.note:
        action_details += f" ({payload.note})"
    log_audit(db, "PAYROLL_BONUS_SET", "payroll_bonus", f"{payload.user_id}:{payload.month}",
              details=action_details, user=current_user)
    db.commit()
    return {"status": "ok", "user_id": payload.user_id, "month": payload.month, "amount": b.amount, "note": b.note}


class PayrollLockIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    note: str = Field(default="", max_length=255)


def _month_ok(month: str) -> None:
    if not 1 <= int(month[5:7]) <= 12:
        raise HTTPException(status_code=422, detail="Invalid month.")


@router.get("/api/payroll/locks")
def list_payroll_locks(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    rows = db.query(PayrollMonthLock).order_by(PayrollMonthLock.month.desc()).all()
    return [{"month": r.month, "locked_at": r.locked_at.isoformat() if r.locked_at else None, "locked_by": r.locked_by, "note": r.note} for r in rows]


@router.post("/api/payroll/lock")
def lock_payroll_month(payload: PayrollLockIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Close a finished month: its bonuses stop changing. Only past months can be locked."""
    _month_ok(payload.month)
    if payload.month >= clock.today().strftime("%Y-%m"):
        raise HTTPException(status_code=409, detail="month_not_finished")
    with WRITE_LOCK:
        if db.get(PayrollMonthLock, payload.month):
            raise HTTPException(status_code=409, detail="payroll_month_locked")
        db.add(PayrollMonthLock(month=payload.month, locked_by=current_user.id, note=payload.note))
        log_audit(db, "PAYROLL_MONTH_LOCKED", "payroll_month", payload.month, details=f"Payroll {payload.month} locked. {payload.note}".strip(), user=current_user)
        db.commit()
    return {"status": "locked", "month": payload.month}


@router.post("/api/payroll/unlock")
def unlock_payroll_month(payload: PayrollLockIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Reopen a locked month. A written reason is required and goes to the audit log."""
    _month_ok(payload.month)
    if not payload.note.strip():
        raise HTTPException(status_code=422, detail="reason_required")
    with WRITE_LOCK:
        row = db.get(PayrollMonthLock, payload.month)
        if not row:
            raise HTTPException(status_code=404, detail="not_locked")
        db.delete(row)
        log_audit(db, "PAYROLL_MONTH_UNLOCKED", "payroll_month", payload.month, details=f"Payroll {payload.month} unlocked: {payload.note}", user=current_user, severity="warning")
        db.commit()
    return {"status": "unlocked", "month": payload.month}


@router.get("/api/payroll/payslips")
def payslips(
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    user_id: Optional[int] = Query(default=None),
    lang: str = Query(default="ar", pattern="^(ar|en)$"),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Owner only: A4 payslip PDF, one page per employee (or just `user_id`); fmt=xlsx gives the payroll sheet. Read only."""
    from fastapi.responses import Response
    from app.modules.hr.payslip import build_payslips_pdf
    from app.shared.services import get_settings_dict

    rep = build_report(db, current_user, month, None, 10)
    emps = [e for e in rep["employees"] if not user_id or e["user_id"] == user_id]
    if user_id and not emps:
        raise HTTPException(status_code=404, detail="Employee not found.")
    if fmt == "xlsx":
        from app.modules.hr.payslip import build_payslips_xlsx
        return Response(content=build_payslips_xlsx(emps, rep["month"], lang),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="payroll-{rep["month"]}.xlsx"'})
    pdf = build_payslips_pdf(emps, rep["month"], get_settings_dict(db), lang)
    name = f"payslip-{rep['month']}" + (f"-{user_id}" if user_id else "") + ".pdf"
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})
