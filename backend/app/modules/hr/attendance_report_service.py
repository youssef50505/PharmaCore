"""Monthly attendance report and payroll: hours, lateness, overtime, absence, bonuses and the month lock."""

import calendar
import json
import math
import re
from datetime import date, datetime, time, timedelta
from typing import Optional
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session
from app.core.monthcheck import check_year_month
from app.core.database import WRITE_LOCK
from app.core.permissions import has_role, is_owner
from app.models import (
    Attendance,
    Leave,
    PayrollBonus,
    PayrollMonthLock,
    PayrollSnapshot,
    Sale,
    SystemSetting,
    User,
    WorkSession,
)
from app.schemas import PayrollBonusIn
from app.core.security import log_audit
from app.modules.hr.session_hours import _union_seconds
from app.core import clock
from app.modules.hr.attendance_service import sweep_auto_checkout
from app.core.errors import ApiError
from app.shared.document_identity import (
    IDENTITY_NOT_FROZEN_NOTE, IDENTITY_NOT_FROZEN_NOTE_AR, PAYSLIP, freeze_identity, paper_identity,
    payslip_month_id,
)

from app.modules.hr.attendance_report_schemas import PayrollLockIn
from app.shared.services import D, money_round
from app.core.json_money import dump_exact
from decimal import Decimal


DEFAULT_WEEKLY_OFF = {4}  # Python weekday(): Friday


DAY_NUMBERS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}


UNCLOSED_CAP_HOURS = 12


RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*[-\u2013to]+\s*(\d{1,2}):(\d{2})")


def parse_weekly_off(text: str) -> set[int]:
    """Employee's weekly day(s) off as Python weekday numbers; default Friday."""
    days = {DAY_NUMBERS[p.strip().lower()] for p in (text or "").split(",") if p.strip().lower() in DAY_NUMBERS}
    return days or DEFAULT_WEEKLY_OFF


def _scheduled_days(start: date, end: date, weekly_off: set[int]) -> int:
    """Days in the range the employee was on duty, his weekly day(s) off left out."""
    n, d = 0, start
    while d <= end:
        if d.weekday() not in weekly_off:
            n += 1
        d += timedelta(days=1)
    return n


def parse_schedule(text: str) -> Optional[tuple[time, time]]:
    m = RANGE.search(text or "")
    if not m:
        return None
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    # a 24:00 END is the common way to write "ends at midnight": same as 00:00 (day_bounds pushes it to the next
    # day). Anything else past 23:59 is not a time; returning None here used to drop the schedule silently.
    if h1 > 23 or h2 > 24 or m1 > 59 or m2 > 59 or (h2 == 24 and m2):
        return None
    return time(h1, m1), time(h2 % 24, m2)


def day_bounds(day: date, start: time, end: time) -> tuple[datetime, datetime]:
    s = datetime.combine(day, start)
    e = datetime.combine(day, end)
    if e <= s:  # night shift ends the next morning
        e += timedelta(days=1)
    return s, e


PAYROLL_DIVISOR_KEY = "payroll_hours_divisor"      # salary / this = hourly rate (default 208)


OT_DAY_KEY = "overtime_multiplier_day"             # default daytime overtime multiplier


OT_NIGHT_KEY = "overtime_multiplier_night"         # default night-time overtime multiplier


def _bounded_float(raw, default, lo=None, hi=None):
    """A stored number, or the default when it is missing, not a finite number, or outside [lo, hi].
    Pay settings are free text in the database, so a bad value must never turn into NaN or negative pay."""
    try:
        v = float(raw) if raw is not None and raw != "" else default
    except ValueError:
        return default
    if not math.isfinite(v) or (lo is not None and v < lo) or (hi is not None and v > hi):
        return default
    return v


def setting_float(db, key, default, lo=None, hi=None):
    """One setting from the database, validated by _bounded_float."""
    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
    return _bounded_float(row.value if row is not None else None, default, lo, hi)


def pay_settings(db, values=None) -> dict:
    """All three pay settings in one query. The monthly report reads them once and passes them
    to pay_block for every employee, instead of two queries per employee. `values` is a prefetched
    key->value map so the report can fold this into a single settings read with the statutory ones."""
    if values is None:
        rows = db.query(SystemSetting).filter(SystemSetting.key.in_((PAYROLL_DIVISOR_KEY, OT_DAY_KEY, OT_NIGHT_KEY))).all()
        values = {r.key: r.value for r in rows}
    return {
        "divisor": _bounded_float(values.get(PAYROLL_DIVISOR_KEY), 208.0, 1, 744),
        "day": _bounded_float(values.get(OT_DAY_KEY), 1.35, 1, 10),
        "night": _bounded_float(values.get(OT_NIGHT_KEY), 1.7, 1, 10),
    }


def pay_block(db, u: User, hours: float, settings: Optional[dict] = None) -> dict:
    """Pay for the month: hourly = salary / divisor; hours past the employee's own
    overtime limit are paid at his multiplier (or the day/night default)."""
    if settings is None:  # a one-off call (payslip, tests) reads the settings itself
        settings = pay_settings(db)
    divisor = settings["divisor"]
    sched = parse_schedule(u.shift_schedule)
    night = bool(sched and sched[0].hour >= 12)  # shifts starting at noon or later count as night
    default_mult = settings["night" if night else "day"]
    mult = u.overtime_multiplier if u.overtime_multiplier else default_mult
    # salary and allowance are Decimal columns now (#2543): the hourly rate is a division of money, so it is done in
    # Decimal and rounded at the printed line, never through a float
    hourly = D(u.salary or 0) / D(divisor)
    limit = u.overtime_limit_hours
    ot_hours = max(0.0, hours - limit) if limit else 0.0
    regular_hours = hours - ot_hours
    regular_pay = money_round(hourly * D(regular_hours))
    overtime_pay = money_round(hourly * D(mult) * D(ot_hours))
    allowance = money_round(getattr(u, "allowance", 0) or 0)  # fixed monthly, part of gross, never deducted
    return {
        "salary": money_round(u.salary or 0),
        "hourly_rate": money_round(hourly),
        "overtime_limit_hours": limit,
        "overtime_multiplier": mult,
        "overtime_paid_hours": round(ot_hours, 2),
        "regular_pay": regular_pay,
        "overtime_pay": overtime_pay,
        "allowance_amount": allowance,
        # the total is the sum of the printed (rounded) lines, so a payslip always adds up
        "total_pay": money_round(regular_pay + overtime_pay + allowance),
    }


def _report_window(month: Optional[str]) -> tuple[int, int, date, date, datetime]:
    """The month the report covers: year, month, first day, last day, and the first midnight of the next month."""
    today = clock.today()
    y, m = (int(month[:4]), int(month[5:])) if month else (today.year, today.month)
    check_year_month(y, m)
    first, last = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    month_end = datetime.combine(last + timedelta(days=1), time.min)  # first midnight of the next month
    return y, m, first, last, month_end


def _report_users(db: Session, current_user: User, branch_id: Optional[int], first: date, last: date) -> list[User]:
    """Everyone the report lists, in id order: active staff, anyone who worked this month, and a leaver's last month."""
    # Someone deactivated mid-month still gets paid for the hours he worked: include inactive staff who have
    # attendance in this month (they were dropped from the payroll the moment the account was switched off).
    worked_this_month = db.query(Attendance.user_id).filter(Attendance.work_date >= first, Attendance.work_date <= last)
    # A monthly-salaried leaver with no attendance rows is paid pro rata for the days he worked up to his last
    # day, so his last month must list him even though nothing was recorded in it.
    left_this_month = and_(User.termination_date.isnot(None), User.termination_date >= first, User.termination_date <= last)
    uq = db.query(User).filter(or_(User.is_active == True, User.id.in_(worked_this_month), left_this_month))  # noqa: E712
    if not is_owner(current_user) and current_user.branch_id:
        uq = uq.filter(User.branch_id == current_user.branch_id)
    elif branch_id:
        uq = uq.filter(User.branch_id == branch_id)
    return uq.order_by(User.id).all()


def _report_inputs(db: Session, users: list[User], first: date, last: date) -> tuple[dict, dict, dict, dict]:
    """What the per-employee rows are built from: attendance by user and day, leave days, permission hours, review counts."""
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
    return by_user, leave_days_by_user, permission_hours_by_user, review_by_user


def _apply_owner_totals(db: Session, out: list[dict], users: list[User], current_user: User, month_key: str, grace: int, stat) -> None:
    """Owner-only money on top of each row: advances, statutory deductions and the rota comparison, in place."""
    if is_owner(current_user) and out:
        from app.modules.hr.advance_service import month_deductions  # owner only: advances are never shown to a shift manager
        from app.modules.hr.statutory import statutory_deductions
        from app.shared.services import D, money_float, money_round
        ded = month_deductions(db, [e["user_id"] for e in out], month_key)
        insured_by_id = {u.id: u.insured_salary for u in users}  # per-employee insurance base (issue 241 phase 2)
        employer_pct_by_id = {u.id: u.insurance_employer_pct for u in users}  # per-employee employer share (issue 1317)
        for e in out:
            d = ded[e["user_id"]]
            e["advance_deduction"] = float(d["deduction"])
            e["advance_outstanding"] = float(d["outstanding"])
            e["advance_lines"] = d["lines"]
            if "total_pay" in e:
                if e.get("pro_rata") or e.get("full_salary_no_attendance"):
                    # pro rata for the month he joined or left, the whole month when nothing was recorded at all.
                    # The total is summed from the lines the payslip prints: writing the pro rata figure straight
                    # into total_pay is how the monthly allowance disappeared from pay while the slip kept showing
                    # it, so the paper did not add up to itself (#2017).
                    e["regular_pay"] = e["pro_rata_amount"]
                    e["overtime_pay"] = e["overtime_paid_hours"] = 0.0
                    e["allowance_amount"] = e.get("pro_rata_allowance", e.get("allowance_amount", 0.0))
                    e["total_pay"] = money_round(D(e["regular_pay"]) + D(e["overtime_pay"]) + D(e["allowance_amount"]))
                gross = D(str(e["total_pay"])) + D(str(e.get("bonus_amount", 0)))
                st = statutory_deductions(stat, gross, insured_by_id.get(e["user_id"]), employer_pct_by_id.get(e["user_id"]))
                e["insurance_employee"] = money_float(st["insurance_employee"])
                # the employer's own share: accrued by the run (6150 / 2220), never deducted from the employee
                e["insurance_employer"] = money_float(st["insurance_employer"])
                e["insurance_employer_pct"] = money_float(st["insurance_employer_pct"])
                # no percentage anywhere means no accrual, and the sheet says so instead of guessing a rate
                e["insurance_employer_missing"] = st["insurance_employer_pct"] <= 0
                e["income_tax"] = money_float(st["income_tax"])
                # what the absence cost, priced at the same hourly rate. Not subtracted again: an absent day carries
                # no hours, so the pay already leaves it out (subtracting here would charge it twice).
                e["absence_pay"] = money_float(money_round(D(str(e.get("hourly_rate", 0))) * D(str(e.get("absence_hours", 0)))))
                e["pay_after_advances"] = money_round(D(e["total_pay"]) - D(d["deduction"]))
                e["net_pay"] = money_float(gross - D(str(d["deduction"])) - st["insurance_employee"] - st["income_tax"])
        from app.modules.hr.rota_service import compare_rows  # owner only: scheduled-vs-actual from the weekly rota
        rota = {r["user_id"]: r for r in compare_rows(db, month_key, grace)["employees"]}
        for e in out:
            r = rota.get(e["user_id"])
            e["rota_scheduled_hours"] = r["scheduled_so_far"] if r else None
            e["rota_difference"] = r["difference"] if r else None
            e["rota_late_count"] = r["late_count"] if r else None
            e["rota_absent_count"] = r["absent_count"] if r else None


def _owner_sales_and_bonuses(db: Session, current_user: User, first: date, last: date, month_key: str) -> tuple[dict, dict]:
    """Sales per cashier and the month's bonus rows. Owner only: a shift manager reads neither."""
    if not is_owner(current_user):
        return {}, {}
    sales_by_user = dict(
        db.query(Sale.cashier_id, func.coalesce(func.sum(Sale.total_amount), 0.0))
        .filter(Sale.status == "completed", Sale.created_at >= datetime.combine(first, time(0, 0)),
                Sale.created_at < datetime.combine(last, time(0, 0)) + timedelta(days=1))
        .group_by(Sale.cashier_id)
        .all()
    )
    bonuses = {
        b.user_id: b
        for b in db.query(PayrollBonus).filter(PayrollBonus.month == month_key).all()
    }
    return sales_by_user, bonuses


def _row_extras(sales_by_user: dict, bonuses: dict, uid: int) -> dict:
    """The employee's month sales and bonus on the row: zeros and an empty note when he has neither."""
    b = bonuses.get(uid)
    return {
        "month_sales": round(float(sales_by_user.get(uid, 0.0)), 2),
        "bonus_amount": round(b.amount, 2) if b else 0.0,
        "bonus_note": b.note if b else "",
    }


def _owner_pay_and_statutory(db: Session) -> tuple[dict, dict]:
    """Pay settings and statutory rates from one settings read for the whole report. Owner only."""
    from app.modules.hr.statutory import DEFAULTS as STATUTORY_DEFAULTS, statutory_settings  # owner only: statutory rates too
    keys = (PAYROLL_DIVISOR_KEY, OT_DAY_KEY, OT_NIGHT_KEY) + tuple(STATUTORY_DEFAULTS)
    setting_values = {r.key: r.value for r in db.query(SystemSetting).filter(SystemSetting.key.in_(keys)).all()}  # ONE settings read for the whole report
    return pay_settings(db, setting_values), statutory_settings(db, setting_values)


def _month_hours(days: dict, sched, today: date, now: datetime, month_end: datetime) -> tuple[float, float, float, list[str]]:
    """Hours worked this month, split into session and manual hours, plus the days whose checkout was never written."""
    unclosed_days: list[str] = []
    hours = session_hours = manual_hours = 0.0
    for d, rows in days.items():
        sched_end = day_bounds(d, *sched)[1] if sched else None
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
                # a check-in after the scheduled end (evening cover) is bounded by the cap alone;
                # clamping to a sched_end before the check-in would record real work as 0 hours
                end = min(sched_end, cap) if sched_end and sched_end > a.check_in else cap
                # A row without a check-out is still running (or was never closed): it can never count hours that
                # have not been worked yet, and hours past this month's last midnight belong to the next month.
                # Without the month cut a night shift started on the last day of the month paid its whole night
                # here, and the next month counted the same hours again once the session closed.
                end = min(end, now, month_end)
                if d.isoformat() not in unclosed_days:
                    unclosed_days.append(d.isoformat())
            if end > a.check_in:
                spans.append((a.check_in, end))
                (sess_spans if a.source == "session" else man_spans).append((a.check_in, end))
        # union per day: a manual check-in overlapping a session is counted once, not twice
        hours += _union_seconds(spans) / 3600
        session_hours += _union_seconds(sess_spans) / 3600
        manual_hours += _union_seconds(man_spans) / 3600
    return hours, session_hours, manual_hours, unclosed_days


def _punctuality(u: User, sched, days: dict, user_leave_days: dict, weekly_off: set[int], first: date, last: date,
                 now: datetime, grace: int) -> dict:
    """Late, early-leave, overtime and absent days for one employee, judged day by day over the month."""
    late_days, early_days, absent_days, overtime_days = [], [], [], []
    late_min = early_min = overtime_min = 0
    absence_hours = 0.0
    if sched:
        created = u.created_at.date() if u.created_at else first
        d = first
        # a leaver is judged only up to his last day, never absent after he left
        judge_until = last
        if not u.is_active:
            judge_until = min(last, u.termination_date or (max(days) if days else first))
        while d <= judge_until:
            if d.weekday() not in weekly_off and d >= created:
                if d in user_leave_days and user_leave_days[d] != "permission":  # approved full-day leave is not an absence
                    d += timedelta(days=1)
                    continue
                s, e = day_bounds(d, *sched)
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
                    absence_hours += (e - s).total_seconds() / 3600
            d += timedelta(days=1)
    return {"late_days": late_days, "late_minutes": late_min, "early_days": early_days,
            "early_leave_minutes": early_min, "overtime_days": overtime_days, "overtime_minutes": overtime_min,
            "absent_days": absent_days, "absence_hours": absence_hours}


def _pro_rata_fields(u: User, sched, days: dict, first: date, last: date, weekly_off: set[int], allowance: float) -> dict:
    """A monthly salary with no attendance rows at all: pro rata for the month he joined or left, else the whole month."""
    pro_rata, pro_rata_days, pro_rata_scheduled, pro_rata_amount = False, 0, 0, 0.0
    # the fixed monthly allowance is an earning on the payslip, so it follows the same days the salary does
    pro_rata_allowance = allowance
    full_salary_no_attendance = False
    if sched and not days and (u.salary or 0) > 0:
        started = bool(u.hire_date and first <= u.hire_date <= last)
        left = bool(u.termination_date and first <= u.termination_date <= last)
        if started or left:
            employed_from = max(first, u.hire_date) if u.hire_date else first
            employed_to = min(last, u.termination_date) if u.termination_date else last
            if employed_from <= employed_to:
                pro_rata_scheduled = _scheduled_days(first, last, weekly_off)
                pro_rata_days = _scheduled_days(employed_from, employed_to, weekly_off)
                pro_rata_amount = round(float(u.salary or 0) * pro_rata_days / pro_rata_scheduled, 2)
                pro_rata_allowance = round(allowance * pro_rata_days / pro_rata_scheduled, 2)
                pro_rata = True
        else:
            # A monthly salary is the month's pay, not an hourly total. No attendance rows means nothing was
            # recorded, not that nothing is owed, and paying zero for a full month is the worst number this
            # screen can show. The row pays the month and says why, so an owner who expected deductions sees
            # the reason instead of a zero.
            pro_rata_amount = round(float(u.salary or 0), 2)
            full_salary_no_attendance = True
    return {"pro_rata": pro_rata, "pro_rata_days": pro_rata_days,
            "pro_rata_scheduled_days": pro_rata_scheduled, "pro_rata_amount": pro_rata_amount,
            "pro_rata_allowance": pro_rata_allowance,
            # no attendance rows in a full month: the full salary is paid and the row says so
            "full_salary_no_attendance": full_salary_no_attendance}


def build_report(db: Session, current_user: User, month: Optional[str], branch_id: Optional[int], grace: int) -> dict:
    """The attendance report computation, shared by the API endpoint and the payroll export."""
    today = clock.today()
    y, m, first, last, month_end = _report_window(month)
    now = clock.now()
    users = _report_users(db, current_user, branch_id, first, last)
    by_user, leave_days_by_user, permission_hours_by_user, review_by_user = _report_inputs(db, users, first, last)

    month_key = f"{y:04d}-{m:02d}"
    sales_by_user, bonuses = _owner_sales_and_bonuses(db, current_user, first, last, month_key)
    if is_owner(current_user):
        pays, stat = _owner_pay_and_statutory(db)
    else:
        pays = stat = None

    out = []
    for u in users:
        sched = parse_schedule(u.shift_schedule)
        weekly_off = parse_weekly_off(u.weekly_off)
        days = by_user.get(u.id, {})
        user_leave_days = leave_days_by_user.get(u.id, {})
        # full-day leave (vacation/sick/unpaid) skips the day; a permission is partial-day and does not
        leave_list = [{"date": d.isoformat(), "kind": k} for d, k in sorted(user_leave_days.items())
                      if d.weekday() not in weekly_off and k != "permission"]
        permission_list = [{"date": d.isoformat(), "hours": h} for d, h in sorted(permission_hours_by_user.get(u.id, {}).items())]
        hours, session_hours, manual_hours, unclosed_days = _month_hours(days, sched, today, now, month_end)
        punct = _punctuality(u, sched, days, user_leave_days, weekly_off, first, last, now, grace)
        absent_days, absence_hours = punct["absent_days"], punct["absence_hours"]
        # a monthly-salaried employee with no attendance rows at all is paid for the days he was employed: the month
        # he leaves, or the month he starts. Anyone with rows keeps the hourly pay exactly as before.
        allowance = round(float(getattr(u, "allowance", 0.0) or 0.0), 2)
        pro = _pro_rata_fields(u, sched, days, first, last, weekly_off, allowance)
        if pro["pro_rata"]:
            absent_days, absence_hours = [], 0.0  # he is paid for the days he was employed: not listed as absent
        out.append({
            "user_id": u.id,
            **({"pro_rata": pro["pro_rata"], "pro_rata_days": pro["pro_rata_days"],
                "pro_rata_scheduled_days": pro["pro_rata_scheduled_days"], "pro_rata_amount": pro["pro_rata_amount"],
                "pro_rata_allowance": pro["pro_rata_allowance"],
                "full_salary_no_attendance": pro["full_salary_no_attendance"]}
               if is_owner(current_user) else {}),
            "name_en": u.full_name_en,
            "name_ar": u.full_name_ar,
            "role": u.role,
            "branch_id": u.branch_id,
            "is_active": bool(u.is_active),
            "schedule": u.shift_schedule,
            "schedule_known": sched is not None,
            "days_worked": len(days),
            "hours": round(hours, 2),
            "session_hours": round(session_hours, 2),
            "manual_hours": round(manual_hours, 2),
            "needs_review_count": review_by_user.get(u.id, 0),
            "late_count": len(punct["late_days"]),
            "late_minutes": punct["late_minutes"],
            "late_days": punct["late_days"],
            "early_leave_count": len(punct["early_days"]),
            "early_leave_minutes": punct["early_leave_minutes"],
            "early_days": punct["early_days"],
            "absent_count": len(absent_days),
            "absent_days": absent_days,
            "absence_hours": round(absence_hours, 2),
            "overtime_count": len(punct["overtime_days"]),
            "overtime_minutes": punct["overtime_minutes"],
            "overtime_days": punct["overtime_days"],
            "unclosed_days": unclosed_days,
            "weekly_off": u.weekly_off or "Friday",
            "leave_count": len(leave_list),
            "leave_days": leave_list,
            "permission_count": len(permission_list),
            "permission_hours": round(sum(p["hours"] for p in permission_list), 2),
            "permission_days": permission_list,
            **(pay_block(db, u, hours, pays) if is_owner(current_user) else {}),
            **(_row_extras(sales_by_user, bonuses, u.id) if is_owner(current_user) else {}),
        })
    if is_owner(current_user) and out:
        _apply_owner_totals(db, out, users, current_user, month_key, grace, stat)
    return {"month": month_key, "grace_minutes": grace, "employees": out}


def month_ok(month: str) -> None:
    if not 1 <= int(month[5:7]) <= 12:
        raise ApiError(422, "month_invalid", "Invalid month.")


def locked_snapshot(db: Session, month: str) -> Optional[list[dict]]:
    """The employee rows stored when `month` was locked (latest version), or None when the month is open
    or was locked before snapshots existed."""
    if not db.get(PayrollMonthLock, month):
        return None
    top = db.query(func.max(PayrollSnapshot.version)).filter(PayrollSnapshot.month == month).scalar()
    if not top:
        return None
    rows = (db.query(PayrollSnapshot).filter(PayrollSnapshot.month == month, PayrollSnapshot.version == top)
            .order_by(PayrollSnapshot.user_id).all())
    return [json.loads(r.data, parse_float=Decimal) for r in rows]


def month_report(db: Session, current_user: User, month: Optional[str], branch_id: Optional[int], grace: int, live: bool = False) -> dict:
    """The owner's report for a month. A locked month returns the numbers frozen at lock time (`locked: true`);
    `live` recomputes them so the owner can see what would differ."""
    key = month or clock.today().strftime("%Y-%m")
    if is_owner(current_user) and not live:
        snap = locked_snapshot(db, key)
        if snap is not None:
            if branch_id:
                snap = [e for e in snap if e.get("branch_id") == branch_id]
            return {"month": key, "grace_minutes": 10, "employees": snap, "locked": True}
    rep = build_report(db, current_user, month, branch_id, grace)
    rep["locked"] = bool(db.get(PayrollMonthLock, rep["month"]))
    return rep


def attendance_report(month: Optional[str], branch_id: Optional[int], grace: int, db: Session, current_user: User, live: bool = False):
    if not has_role(current_user, "admin", "shift_manager"):
        raise ApiError(403, "attendance_report_forbidden", "Not allowed.")
    sweep_auto_checkout(db)
    return month_report(db, current_user, month, branch_id, grace, live)


def set_payroll_bonus(payload: PayrollBonusIn, db: Session, current_user: User):
    with WRITE_LOCK:  # the lock check and the write are one step: lock_payroll_month takes the same lock
        return _set_payroll_bonus_locked(payload, db, current_user)


def _set_payroll_bonus_locked(payload: PayrollBonusIn, db: Session, current_user: User):
    if db.get(PayrollMonthLock, payload.month):
        raise ApiError(409, "payroll_month_locked", "payroll_month_locked")
    u = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
    if not u:
        raise ApiError(404, "employee_not_found", "Employee not found.")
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


def list_payroll_locks(db: Session, current_user: User):
    rows = db.query(PayrollMonthLock).order_by(PayrollMonthLock.month.desc()).all()
    return [{"month": r.month, "locked_at": r.locked_at.isoformat() if r.locked_at else None, "locked_by": r.locked_by, "note": r.note} for r in rows]


def lock_payroll_month(payload: PayrollLockIn, db: Session, current_user: User):
    month_ok(payload.month)
    if payload.month >= clock.today().strftime("%Y-%m"):
        raise ApiError(409, "month_not_finished", "This month is not over yet. Close it after its last day.")
    with WRITE_LOCK:
        if db.get(PayrollMonthLock, payload.month):
            raise ApiError(409, "payroll_month_locked", "payroll_month_locked")
        db.add(PayrollMonthLock(month=payload.month, locked_by=current_user.id, note=payload.note))
        # The payslip prints the seller that stood when the month was closed, not the one standing when it is
        # reprinted (#2613): the row is written in the lock's own transaction, so a locked month cannot exist without
        # the identity it was closed under.
        from app.shared.services import get_settings_dict
        freeze_identity(db, PAYSLIP, payslip_month_id(payload.month), get_settings_dict(db))
        # freeze every employee's figures in the same transaction as the lock
        rows = build_report(db, current_user, payload.month, None, 10)["employees"]
        version = int(db.query(func.max(PayrollSnapshot.version)).filter(PayrollSnapshot.month == payload.month).scalar() or 0) + 1
        for e in rows:
            # the frozen snapshot is money, so it is written with the exact-decimal renderer and read back as
            # Decimal: json.dumps would refuse a Decimal, and json.loads would hand back a float (#2543)
            db.add(PayrollSnapshot(month=payload.month, user_id=e["user_id"], version=version, data=dump_exact(e)))
        log_audit(db, "PAYROLL_MONTH_LOCKED", "payroll_month", payload.month, details=f"Payroll {payload.month} locked. {payload.note}".strip(), user=current_user)
        db.commit()
    return {"status": "locked", "month": payload.month}


def unlock_payroll_month(payload: PayrollLockIn, db: Session, current_user: User):
    month_ok(payload.month)
    if not payload.note.strip():
        raise ApiError(422, "reason_required", "reason_required")
    with WRITE_LOCK:
        row = db.get(PayrollMonthLock, payload.month)
        if not row:
            raise ApiError(404, "not_locked", "not_locked")
        db.delete(row)
        log_audit(db, "PAYROLL_MONTH_UNLOCKED", "payroll_month", payload.month, details=f"Payroll {payload.month} unlocked: {payload.note}", user=current_user, severity="warning")
        db.commit()
    return {"status": "unlocked", "month": payload.month}


def payslips(month: Optional[str], user_id: Optional[int], lang: str, fmt: str, db: Session, current_user: User, live: bool = False):
    from fastapi.responses import Response
    from app.modules.hr.payslip import build_payslips_pdf
    from app.shared.services import get_settings_dict

    rep = month_report(db, current_user, month, None, 10, live)
    emps = [e for e in rep["employees"] if not user_id or e["user_id"] == user_id]
    if user_id and not emps:
        raise ApiError(404, "employee_not_found", "Employee not found.")
    if fmt == "xlsx":
        from app.modules.hr.payslip import build_payslips_xlsx
        return Response(content=build_payslips_xlsx(emps, rep["month"], lang),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="payroll-{rep["month"]}.xlsx"'})
    # A locked month reads the identity frozen when it closed. A month that is not locked has none and is not given
    # one: the slip prints today's settings and says so on its own line, so a draft payslip is never mistaken for the
    # paper an employee was handed.
    settings = get_settings_dict(db)
    if db.get(PayrollMonthLock, rep["month"]) is not None:
        paper_settings, identity_note = paper_identity(db, PAYSLIP, payslip_month_id(rep["month"]), settings, None, lang)
    else:
        paper_settings = settings
        identity_note = IDENTITY_NOT_FROZEN_NOTE_AR if lang == "ar" else IDENTITY_NOT_FROZEN_NOTE
    pdf = build_payslips_pdf(emps, rep["month"], paper_settings, lang, identity_note)
    name = f"payslip-{rep['month']}" + (f"-{user_id}" if user_id else "") + ".pdf"
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})
