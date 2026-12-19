"""Advances and loans: the payroll figures, and the rules and queries behind the owner routes. No HTTP here: `api/advances.py`
keeps the paths and the per-process WRITE_LOCK around each writer (tests/test_race_advances.py patches it there)."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.errors import ApiError
from app.models import AdvanceInstallment, EmployeeAdvance, PayrollMonthLock, User
from app.core.security import log_audit
from app.modules.hr.attendance_report_service import locked_snapshot
from app.modules.finance.period_close import assert_expense_day_open
from app.modules.hr.payroll_lock import assert_months_open
from app.shared import dedupe as _dd
from app.shared.dedupe import pg_serialize
from app.shared.services import D, money_float, money_round


def month_deductions(db: Session, user_ids: list[int], period: str) -> dict[int, dict]:
    """Per employee: this month's installments (due or already paid, not skipped) and the outstanding balance.
    Used by the payroll report (owner only)."""
    out: dict[int, dict] = {uid: {"deduction": D(0), "outstanding": D(0), "lines": []} for uid in user_ids}
    advs = (db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.schedule))
            .filter(EmployeeAdvance.user_id.in_(user_ids), EmployeeAdvance.status != "cancelled").all()) if user_ids else []
    for a in advs:
        o = out[a.user_id]
        for i in a.schedule:
            if i.status == "due":
                o["outstanding"] += D(i.amount)
            if i.period == period and i.status in ("due", "paid"):
                o["deduction"] += D(i.amount)
                o["lines"].append({"advance_id": a.id, "period": i.period, "amount": i.amount, "status": i.status, "note": a.note})
    return out


MAX_INSTALLMENTS = 60


def closed_month_message(day: date, what: str) -> str:
    """The refusal for an advance whose money moves on `day` in a closed month: it names the month the owner closed."""
    return (f"The accounting month {day.year:04d}-{day.month:02d} of this advance is closed. "
            f"The owner can reopen it to {what} this advance.")


def _next_period(period: str) -> str:
    y, m = int(period[:4]), int(period[5:])
    return f"{y + (m == 12):04d}-{(m % 12) + 1:02d}"


def outstanding(adv: EmployeeAdvance) -> float:
    if adv.status != "active":
        return 0.0
    return money_float(sum((D(i.amount) for i in adv.schedule if i.status == "due"), D(0)))


def _row(adv: EmployeeAdvance) -> dict:
    return {
        "id": adv.id, "user_id": adv.user_id,
        "user_name_ar": adv.user.full_name_ar if adv.user else "", "user_name_en": adv.user.full_name_en if adv.user else "",
        "amount": adv.amount, "advance_date": adv.advance_date.isoformat(), "note": adv.note,
        "payment_method": adv.payment_method or "cash", "ledger_booked": bool(adv.ledger_booked),
        "installments": adv.installments, "status": adv.status, "outstanding": outstanding(adv),
        "cancel_reason": adv.cancel_reason or "",
        "schedule": [{"id": i.id, "period": i.period, "amount": i.amount, "status": i.status, "skip_reason": i.skip_reason or ""} for i in adv.schedule],
    }


def _load(db: Session, advance_id: int) -> EmployeeAdvance:
    adv = db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.user), joinedload(EmployeeAdvance.schedule)).filter(EmployeeAdvance.id == advance_id).first()
    if not adv:
        raise ApiError(404, "advance_not_found", "Advance not found.")
    return adv


def _create_advance_locked(db, request, current_user, emp, payload, total):
    adv = EmployeeAdvance(user_id=emp.id, amount=money_float(total), advance_date=payload.advance_date, note=payload.note.strip(),
                          installments=payload.installments, created_by=current_user.id,
                          payment_method=payload.payment_method, ledger_booked=True)
    db.add(adv)
    db.flush()
    each = money_round(total / payload.installments)
    period = f"{payload.advance_date.year:04d}-{payload.advance_date.month:02d}"
    left = total
    for n in range(payload.installments):
        amt = left if n == payload.installments - 1 else each
        left -= amt
        db.add(AdvanceInstallment(advance_id=adv.id, period=period, amount=money_float(amt)))
        period = _next_period(period)
    log_audit(db, "ADVANCE_CREATED", "employee_advance", str(adv.id),
              f"Advance {money_float(total)} to {emp.username} in {payload.installments} installment(s) from {payload.advance_date}.", user=current_user, request=request)
    db.commit()
    return _row(_load(db, adv.id))


def check_create(db: Session, payload):
    emp = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
    if not emp:
        raise ApiError(404, "employee_not_found", "Employee not found.")
    total = money_round(D(payload.amount))
    if total < D("0.01"):
        raise ApiError(422, "advance_amount_too_small", "Advance amount is too small.")
    each0 = money_round(total / payload.installments)
    if each0 < D("0.01") or total - each0 * (payload.installments - 1) < D("0.01"):
        raise ApiError(422, "advance_installments_too_many", "Too many installments for this amount (each must be at least 0.01).")
    return emp, total


def create_advance_locked(db: Session, request, current_user, emp, payload, total) -> dict:
    pg_serialize(db, f"advance:{current_user.id}:{emp.id}", "advance", emp.id)
    # installments land in payroll months; a locked month's pay must not move (payroll-month-lock rule 4)
    first = f"{payload.advance_date.year:04d}-{payload.advance_date.month:02d}"
    periods = [first]
    for _ in range(payload.installments - 1):
        periods.append(_next_period(periods[-1]))
    assert_months_open(db, periods)
    # the money leaves on the advance date, so that day's books must still be open (409 period_closed)
    assert_expense_day_open(db, payload.advance_date, closed_month_message(payload.advance_date, "record"))
    # A double-click or a retry within a few seconds returns the advance the first request made.
    dup = (db.query(EmployeeAdvance)
           .filter(EmployeeAdvance.user_id == emp.id, EmployeeAdvance.amount == money_float(total), EmployeeAdvance.advance_date == payload.advance_date,
                   EmployeeAdvance.installments == payload.installments, EmployeeAdvance.note == payload.note.strip(),
                   EmployeeAdvance.created_by == current_user.id, EmployeeAdvance.status != "cancelled",
                   EmployeeAdvance.created_at >= _dd.window_start())
           .order_by(EmployeeAdvance.id.desc()).first())
    if dup:
        return _row(_load(db, dup.id))
    return _create_advance_locked(db, request, current_user, emp, payload, total)


def list_advances(db: Session, user_id, status, limit: int, offset: int) -> dict:
    q = db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.user), joinedload(EmployeeAdvance.schedule))
    if user_id:
        q = q.filter(EmployeeAdvance.user_id == user_id)
    if status:
        q = q.filter(EmployeeAdvance.status == status)
    rows = q.order_by(EmployeeAdvance.id.desc()).offset(offset).limit(limit).all()
    return {"advances": [_row(a) for a in rows]}


def balances(db: Session) -> dict:
    """Outstanding amount per employee (only employees who have an active advance)."""
    out: dict[int, dict] = {}
    for a in db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.user), joinedload(EmployeeAdvance.schedule)).filter(EmployeeAdvance.status == "active").all():
        r = out.setdefault(a.user_id, {"user_id": a.user_id, "name_ar": a.user.full_name_ar, "name_en": a.user.full_name_en, "advances": 0, "outstanding": 0.0})
        r["advances"] += 1
        r["outstanding"] = money_float(D(r["outstanding"]) + D(outstanding(a)))
    rows = sorted(out.values(), key=lambda r: -r["outstanding"])
    return {"employees": rows, "total_outstanding": money_float(sum((D(r["outstanding"]) for r in rows), D(0)))}


def skip_installment(db: Session, advance_id: int, payload, request, current_user) -> dict:
    pg_serialize(db, "advances-write", "advances")  # one skip/cancel/settle at a time; the check below must see the other's commit
    adv = _load(db, advance_id)
    if adv.status != "active":
        raise ApiError(409, "advance_not_active", "Advance is not active.")
    assert_months_open(db, [payload.period, _next_period(max(i.period for i in adv.schedule))])  # the appended month too
    inst = next((i for i in adv.schedule if i.period == payload.period and i.status in ("due", "skipped")), None)
    if not inst:
        raise ApiError(404, "advance_installment_not_found", "No installment in that month.")
    if inst.status == "skipped":
        raise ApiError(409, "advance_month_already_skipped", "That month is already skipped.")
    inst.status = "skipped"
    inst.skip_reason = payload.reason.strip()
    last = max(i.period for i in adv.schedule)
    db.add(AdvanceInstallment(advance_id=adv.id, period=_next_period(last), amount=inst.amount))
    log_audit(db, "ADVANCE_INSTALLMENT_SKIPPED", "employee_advance", str(adv.id),
              f"Skipped {payload.period} ({inst.amount}) for advance #{adv.id}; moved to the end. {payload.reason.strip()}".strip(), user=current_user, request=request)
    db.commit()
    db.expire_all()
    return _row(_load(db, adv.id))


def cancel_advance(db: Session, advance_id: int, payload, request, current_user) -> dict:
    pg_serialize(db, "advances-write", "advances")
    adv = _load(db, advance_id)
    if adv.status != "active":
        raise ApiError(409, "advance_not_active", "Advance is not active.")
    # An advance whose money is posted is taken out of the books on its own date, so cancelling it rewrites that day
    # and a closed month must refuse first.
    if adv.ledger_booked:
        assert_expense_day_open(db, adv.advance_date, closed_month_message(adv.advance_date, "cancel"))
    # A locked month's payroll already withheld that month's installment from the pay. Cancelling now would leave
    # it 'due' on a cancelled advance, so the withheld money would count as forgiven. Settle the month first
    # (that records what was really recovered and carries the rest), then cancel what remains.
    due_months = sorted({i.period for i in adv.schedule if i.status == "due"})
    locked = [m for m in due_months if db.query(PayrollMonthLock.month).filter(PayrollMonthLock.month == m).first()]
    if locked:
        raise ApiError(409, "advance_unsettled_locked_month",
                       f"Payroll for {locked[0]} is locked and already withheld this advance's installment. Settle that month first, then cancel what remains.")
    left = outstanding(adv)
    adv.status = "cancelled"
    adv.cancel_reason = payload.reason.strip()
    log_audit(db, "ADVANCE_CANCELLED", "employee_advance", str(adv.id),
              f"Cancelled advance #{adv.id} with {left} still outstanding. {payload.reason.strip()}".strip(), user=current_user, severity="warning", request=request)
    db.commit()
    return _row(_load(db, adv.id))


def check_settle_period(payload) -> None:
    if payload.period > clock.today().strftime("%Y-%m"):
        raise ApiError(400, "advance_settle_future_month", "A month that has not started yet cannot be settled.")


@dataclass
class _SettleTally:
    """What one settle run changed: the installments it marked paid, and the parts it carried to the end."""
    paid_total: Decimal = D(0)
    paid_count: int = 0
    carried_total: Decimal = D(0)
    carried_count: int = 0


def _settle_budget(snap: Optional[list[dict]]) -> Optional[dict[int, Decimal]]:
    """What payroll could withhold from each employee in a locked month: pay + bonus, less the insurance and the
    income tax that come off the pay first, never below zero. None when the month has no frozen sheet."""
    if snap is None:
        return None
    return {e["user_id"]: max(money_round(D(str(e.get("total_pay", 0))) + D(str(e.get("bonus_amount", 0)))
                                       - D(str(e.get("insurance_employee", 0))) - D(str(e.get("income_tax", 0)))), D(0))
            for e in snap}


def _carry_installment(db: Session, advance: EmployeeAdvance, inst: AdvanceInstallment, period: str,
                       next_free: str, amt: Decimal, tally: _SettleTally, notes: list[str]) -> str:
    """Nothing was withheld for this employee: skip the month and move the whole installment to `next_free`."""
    inst.status = "skipped"
    inst.skip_reason = f"Payroll {period} had nothing left to withhold from; moved to the end."[:255]
    assert_months_open(db, [next_free])
    db.add(AdvanceInstallment(advance_id=advance.id, period=next_free, amount=money_float(amt)))
    notes.append(f"Advance #{advance.id}: {period} installment {money_float(amt)} carried to {next_free}.")
    tally.carried_total += amt
    tally.carried_count += 1
    return _next_period(next_free)


def _split_installment(db: Session, advance: EmployeeAdvance, inst: AdvanceInstallment, period: str,
                       next_free: str, amt: Decimal, left: Decimal, tally: _SettleTally, notes: list[str]) -> str:
    """Part of the installment fits what payroll withheld: pay that part, carry the rest to `next_free`."""
    rest = money_round(amt - left)
    notes.append(f"Advance #{advance.id}: {period} installment {money_float(amt)} split: {money_float(left)} paid, "
                 f"{money_float(rest)} carried to {next_free}.")
    inst.amount = money_float(left)
    inst.status = "paid"
    tally.paid_total += left
    tally.paid_count += 1
    assert_months_open(db, [next_free])
    db.add(AdvanceInstallment(advance_id=advance.id, period=next_free, amount=money_float(rest)))
    tally.carried_total += rest
    tally.carried_count += 1
    return _next_period(next_free)


def _settle_advance(db: Session, advance: EmployeeAdvance, period: str, budget: Optional[dict[int, Decimal]],
                    tally: _SettleTally, notes: list[str]) -> int:
    """Settle one advance for `period`, and return how many installments it moved to the end of the schedule.
    `budget` is what each employee could still be withheld this month, or None when the month has no frozen
    sheet: then everything due is marked paid, as it was before the sheet existed."""
    due = [i for i in advance.schedule if i.period == period and i.status == "due"]
    if budget is None:
        for i in due:
            i.status = "paid"
            tally.paid_total += D(i.amount)
            tally.paid_count += 1
        return 0
    left = budget.get(advance.user_id, D(0))  # not on the locked sheet: payroll withheld nothing from them
    next_free = _next_period(max(i.period for i in advance.schedule)) if due else None
    moved = 0  # installments appended below are pending, so advance.schedule does not see them yet
    for i in due:
        amt = money_round(D(i.amount))
        if left <= 0:
            next_free = _carry_installment(db, advance, i, period, next_free, amt, tally, notes)
            moved += 1
        elif amt <= left:
            i.status = "paid"
            tally.paid_total += amt
            tally.paid_count += 1
            left = money_round(left - amt)
        else:
            next_free = _split_installment(db, advance, i, period, next_free, amt, left, tally, notes)
            moved += 1
            left = D(0)
    if due:
        budget[advance.user_id] = left
    return moved


def _settle_audit_detail(period: str, tally: _SettleTally, notes: list[str]) -> str:
    """The audit line for a settle run: what it marked paid, and every part it carried with where it went."""
    detail = f"Marked {tally.paid_count} installment(s) paid for {period}, total {money_float(tally.paid_total)}."
    if tally.carried_count:
        detail += (f" Carried {tally.carried_count} unrecovered part(s), total {money_float(tally.carried_total)}: "
                   + " ".join(notes))
    return detail[:1000]


def settle_month(db: Session, payload, request, current_user) -> dict:
    pg_serialize(db, "advances-write", "advances")
    # Settling is the record of what payroll actually withheld. An open month withheld nothing yet, so settling
    # it would mark installments paid, show the advance repaid and let the employee keep the money.
    if not db.get(PayrollMonthLock, payload.period):
        raise ApiError(409, "advance_settle_month_not_locked",
                       "Payroll for this month is not finalized yet. Lock the month, then settle the advance.")
    # A locked month's frozen sheet is the truth about what payroll could withhold. The run never pays an
    # employee whose installments pass pay + bonus (net <= 0), so nothing above that was really withheld from
    # them; marking the whole installment paid would make the unrecovered money vanish (issue 447, owner
    # option 1). Recover only up to pay + bonus: a boundary installment is split (recovered part marked paid,
    # original amount kept in the audit log) and the rest moves to the end of the schedule, like a skipped
    # month. Reverse by deleting the appended installment and restoring the split installment's amount.
    # Employee insurance and income tax come off the pay first (net = pay + bonus - installments - insurance - tax),
    # so what is left to recover installments from is pay + bonus - those two, never below zero.
    budget = _settle_budget(locked_snapshot(db, payload.period))
    tally = _SettleTally()
    notes: list[str] = []
    advs = (db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.schedule))
            .filter(EmployeeAdvance.status == "active").order_by(EmployeeAdvance.id).all())
    for a in advs:
        moved = _settle_advance(db, a, payload.period, budget, tally, notes)
        if not moved and not any(i.status == "due" for i in a.schedule):
            a.status = "settled"
    if tally.paid_count or tally.carried_count:
        log_audit(db, "ADVANCE_MONTH_SETTLED", "employee_advance", payload.period,
                  _settle_audit_detail(payload.period, tally, notes), user=current_user, request=request)
    db.commit()
    return {"period": payload.period, "settled_installments": tally.paid_count, "total": money_float(tally.paid_total),
            "carried_installments": tally.carried_count, "carried_total": money_float(tally.carried_total)}
