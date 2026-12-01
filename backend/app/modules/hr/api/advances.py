"""Employee advances and loans (owner only). An advance is repaid in monthly installments that the
payroll sheet shows as a separate deduction line. The owner can skip a month (the installment moves to the end)."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.errors import ApiError
from app.core.database import WRITE_LOCK, get_db
from app.shared.dedupe import pg_serialize
from app.shared import dedupe as _dd
from app.modules.hr.payroll_lock import assert_months_open
from app.modules.hr.advance_service import month_deductions  # noqa: F401  (kept importable from the router)
from app.models import AdvanceInstallment, EmployeeAdvance, User
from app.core.security import log_audit, require_roles
from app.shared.services import D, money_float, money_round

router = APIRouter()
owner_only = require_roles(["admin"])
MAX_INSTALLMENTS = 60


class AdvanceCreate(BaseModel):
    user_id: int
    amount: float = Field(gt=0, le=10_000_000, allow_inf_nan=False)
    advance_date: date
    installments: int = Field(default=1, ge=1, le=MAX_INSTALLMENTS)
    note: str = Field(default="", max_length=255)


class SkipIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    reason: str = Field(default="", max_length=255)


class SettleIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class CancelIn(BaseModel):
    reason: str = Field(default="", max_length=255)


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
        "installments": adv.installments, "status": adv.status, "outstanding": outstanding(adv),
        "cancel_reason": adv.cancel_reason or "",
        "schedule": [{"id": i.id, "period": i.period, "amount": i.amount, "status": i.status, "skip_reason": i.skip_reason or ""} for i in adv.schedule],
    }


def _load(db: Session, advance_id: int) -> EmployeeAdvance:
    adv = db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.user), joinedload(EmployeeAdvance.schedule)).filter(EmployeeAdvance.id == advance_id).first()
    if not adv:
        raise ApiError(404, "advance_not_found", "Advance not found.")
    return adv


@router.post("/api/advances")
def create_advance(payload: AdvanceCreate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    emp = db.query(User).filter(User.id == payload.user_id, User.is_active == True).first()  # noqa: E712
    if not emp:
        raise ApiError(404, "employee_not_found", "Employee not found.")
    total = money_round(D(payload.amount))
    if total < D("0.01"):
        raise ApiError(422, "advance_amount_too_small", "Advance amount is too small.")
    each0 = money_round(total / payload.installments)
    if each0 < D("0.01") or total - each0 * (payload.installments - 1) < D("0.01"):
        raise ApiError(422, "advance_installments_too_many", "Too many installments for this amount (each must be at least 0.01).")
    with WRITE_LOCK:
        pg_serialize(db, f"advance:{current_user.id}:{emp.id}")
        # installments land in payroll months; a locked month's pay must not move (payroll-month-lock rule 4)
        first = f"{payload.advance_date.year:04d}-{payload.advance_date.month:02d}"
        periods = [first]
        for _ in range(payload.installments - 1):
            periods.append(_next_period(periods[-1]))
        assert_months_open(db, periods)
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


def _create_advance_locked(db, request, current_user, emp, payload, total):
    adv = EmployeeAdvance(user_id=emp.id, amount=money_float(total), advance_date=payload.advance_date, note=payload.note.strip(),
                          installments=payload.installments, created_by=current_user.id)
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


@router.get("/api/advances")
def list_advances(user_id: Optional[int] = Query(default=None), status: Optional[str] = Query(default=None, pattern="^(active|settled|cancelled)$"),
                  limit: int = Query(default=300, ge=1, le=1000), offset: int = Query(default=0, ge=0),
                  db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    q = db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.user), joinedload(EmployeeAdvance.schedule))
    if user_id:
        q = q.filter(EmployeeAdvance.user_id == user_id)
    if status:
        q = q.filter(EmployeeAdvance.status == status)
    rows = q.order_by(EmployeeAdvance.id.desc()).offset(offset).limit(limit).all()
    return {"advances": [_row(a) for a in rows]}


@router.get("/api/advances/balances")
def balances(db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """Outstanding amount per employee (only employees who have an active advance)."""
    out: dict[int, dict] = {}
    for a in db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.user), joinedload(EmployeeAdvance.schedule)).filter(EmployeeAdvance.status == "active").all():
        r = out.setdefault(a.user_id, {"user_id": a.user_id, "name_ar": a.user.full_name_ar, "name_en": a.user.full_name_en, "advances": 0, "outstanding": 0.0})
        r["advances"] += 1
        r["outstanding"] = money_float(D(r["outstanding"]) + D(outstanding(a)))
    rows = sorted(out.values(), key=lambda r: -r["outstanding"])
    return {"employees": rows, "total_outstanding": money_float(sum((D(r["outstanding"]) for r in rows), D(0)))}


@router.post("/api/advances/{advance_id}/skip")
def skip_installment(advance_id: int, payload: SkipIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        pg_serialize(db, "advances-write")  # one skip/cancel/settle at a time; the check below must see the other's commit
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


@router.post("/api/advances/{advance_id}/cancel")
def cancel_advance(advance_id: int, payload: CancelIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        pg_serialize(db, "advances-write")
        adv = _load(db, advance_id)
        if adv.status != "active":
            raise ApiError(409, "advance_not_active", "Advance is not active.")
        left = outstanding(adv)
        adv.status = "cancelled"
        adv.cancel_reason = payload.reason.strip()
        log_audit(db, "ADVANCE_CANCELLED", "employee_advance", str(adv.id),
                  f"Cancelled advance #{adv.id} with {left} still outstanding. {payload.reason.strip()}".strip(), user=current_user, severity="warning", request=request)
        db.commit()
        return _row(_load(db, adv.id))


@router.post("/api/advances/settle")
def settle_month(payload: SettleIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """After the month's payroll is final: mark that month's due installments paid. Fully repaid advances become settled."""
    if payload.period > clock.today().strftime("%Y-%m"):
        raise ApiError(400, "advance_settle_future_month", "A month that has not started yet cannot be settled.")
    with WRITE_LOCK:
        pg_serialize(db, "advances-write")
        total = D(0)
        count = 0
        advs = db.query(EmployeeAdvance).options(joinedload(EmployeeAdvance.schedule)).filter(EmployeeAdvance.status == "active").all()
        for a in advs:
            for i in a.schedule:
                if i.period == payload.period and i.status == "due":
                    i.status = "paid"
                    total += D(i.amount)
                    count += 1
            if not any(i.status == "due" for i in a.schedule):
                a.status = "settled"
        if count:
            log_audit(db, "ADVANCE_MONTH_SETTLED", "employee_advance", payload.period,
                      f"Marked {count} installment(s) paid for {payload.period}, total {money_float(total)}.", user=current_user, request=request)
        db.commit()
        return {"period": payload.period, "settled_installments": count, "total": money_float(total)}
