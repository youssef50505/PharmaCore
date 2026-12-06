"""What the payroll books owe the insurance and tax authority, and the one entry that pays it.

The payroll run credits three payables: 2200 employee insurance withheld, 2210 income tax withheld and 2220 the
employer's own insurance share. Nothing else in the app debits them, so the payment to the authority has to be its own
record: one remittance that debits those accounts for the part it actually closes and credits the drawer or the bank on
the day the money moved. An Expense cannot do this job: it books the remittance as a cost a second time, so the salaries
line would read the gross plus the remittance, and the liabilities would stay on the balance sheet forever.

The split across the three accounts is decided when the remittance is recorded and kept on the row, so the ledger posts
exactly what was closed and never recomputes it from a balance that has moved since.
"""
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import Branch, PayrollPayment, StatutorySettlement, User
from app.modules.finance.period_close import assert_expense_day_open
from app.modules.pos.shift_lifecycle import open_drawer_or_none
from app.shared.values import money_float, money_round

D = Decimal
ZERO = Decimal("0.00")

# (account, key, what it holds), in the order one remittance closes them
PAYABLES = (
    ("2200", "insurance", "employee insurance withheld"),
    ("2210", "tax", "income tax withheld"),
    ("2220", "employer", "employer insurance share"),
)
KEYS = tuple(key for _code, key, _what in PAYABLES)


def _sum(db: Session, column) -> Decimal:
    return D(str(db.query(func.coalesce(func.sum(column), 0)).scalar() or 0)).quantize(Decimal("0.01"))


def credited(db: Session) -> dict:
    """What the payroll books put on the three payables: each pay's withheld insurance and tax, and the employer share."""
    return {"insurance": _sum(db, PayrollPayment.insurance_withheld),
            "tax": _sum(db, PayrollPayment.tax_withheld),
            "employer": _sum(db, PayrollPayment.employer_insurance)}


def settled(db: Session) -> dict:
    """What earlier remittances already closed."""
    return {"insurance": _sum(db, StatutorySettlement.insurance_amount),
            "tax": _sum(db, StatutorySettlement.tax_amount),
            "employer": _sum(db, StatutorySettlement.employer_amount)}


def outstanding(db: Session) -> dict:
    """What is still owed per account and in all, never below zero: this path can close a payable, not overpay it."""
    cr, st = credited(db), settled(db)
    out = {k: max(cr[k] - st[k], ZERO) for k in KEYS}
    out["total"] = sum(out.values(), ZERO)
    return out


def split(db: Session, amount: Decimal) -> dict:
    """The part of `amount` that closes each account, in PAYABLES order, never more than that account still owes."""
    left, due, out = amount, outstanding(db), {}
    for _code, key, _what in PAYABLES:
        take = min(left, due[key])
        out[key] = take
        left -= take
    return out


def closed_month_message(day: date) -> str:
    """The refusal for a remittance dated in a closed month: it names the month the owner closed."""
    return (f"The accounting month {day.year:04d}-{day.month:02d} of this remittance is closed. "
            f"The owner can reopen it to record this payment.")


def _row(s: StatutorySettlement) -> dict:
    return {"id": s.id, "amount": money_float(D(str(s.amount))), "insurance": money_float(D(str(s.insurance_amount))),
            "tax": money_float(D(str(s.tax_amount))), "employer": money_float(D(str(s.employer_amount))),
            "payment_method": s.payment_method, "reference_no": s.reference_no or "", "notes": s.notes or "",
            "paid_at": s.paid_at.isoformat() if s.paid_at else None, "branch_id": s.branch_id}


def record(db: Session, payload, current_user: User) -> dict:
    """Record one payment to the insurance and tax authority and return what is still owed afterwards.

    Refused (400 `settlement_amount_too_small`) below one piaster, (400 `no_statutory_dues`) when nothing is owed,
    (400 `settlement_exceeds_balance`) above what is still owed, and (409 `period_closed`) when the day the money moves
    falls in a month the owner closed."""
    with WRITE_LOCK:
        amt = money_round(D(str(payload.amount)))
        if amt <= ZERO:
            raise ApiError(400, "settlement_amount_too_small", "Remittance amount must be at least 0.01 EGP.")
        due = outstanding(db)
        if due["total"] <= ZERO:
            raise ApiError(400, "no_statutory_dues",
                           "There is nothing left to remit: the insurance, income tax and employer share payables are already settled.")
        if amt > due["total"]:
            raise ApiError(400, "settlement_exceeds_balance",
                           f"The remittance is more than what is still owed ({float(due['total']):.2f} EGP).")
        day = payload.paid_on or clock.today()
        assert_expense_day_open(db, day, closed_month_message(day))
        branch_id = payload.branch_id or current_user.branch_id
        if branch_id is None:
            main_b = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
            branch_id = main_b.id if main_b else None
        if branch_id is not None and not db.query(Branch.id).filter(Branch.id == branch_id).first():
            raise ApiError(404, "branch_not_found", "Branch not found.")
        method = (payload.payment_method or "cash").strip().lower()
        drawer = open_drawer_or_none(db, branch_id, current_user) if method == "cash" and branch_id is not None else None
        parts = split(db, amt)
        paid_at = datetime.combine(day, clock.now().time())
        s = StatutorySettlement(branch_id=branch_id, shift_id=drawer.id if drawer else None, amount=money_float(amt),
                                insurance_amount=money_float(parts["insurance"]), tax_amount=money_float(parts["tax"]),
                                employer_amount=money_float(parts["employer"]), payment_method=method,
                                reference_no=payload.reference_no, notes=payload.notes, paid_by=current_user.id,
                                paid_at=paid_at)
        db.add(s)
        db.flush()
        log_audit(db, "STATUTORY_SETTLEMENT", "ledger", str(s.id),
                  f"Remitted {float(amt):.2f} EGP to the insurance and tax authority", user=current_user)
        db.commit()
        after = outstanding(db)
        return {"settlement": _row(s), "outstanding": {k: money_float(v) for k, v in after.items()}}


def view(db: Session, current_user: Optional[User] = None) -> dict:
    """What is still owed to the authority per account, and the remittances already recorded, newest first."""
    due = outstanding(db)
    rows = db.query(StatutorySettlement).order_by(StatutorySettlement.paid_at.desc(), StatutorySettlement.id.desc()).limit(50).all()
    return {"payables": [{"code": code, "what": what, "outstanding": money_float(due[key])} for code, key, what in PAYABLES],
            "total_outstanding": money_float(due["total"]), "settlements": [_row(s) for s in rows]}
