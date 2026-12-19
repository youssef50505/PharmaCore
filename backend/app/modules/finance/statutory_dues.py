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
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from decimal import Decimal
from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import Branch, PayrollPayment, StatutorySettlement, User
from app.modules.finance.period_close import assert_expense_day_open
from app.modules.pos.shift_lifecycle import open_drawer_or_none
from app.shared.values import money_float, money_for_column, money_round

D = Decimal
ZERO = Decimal("0.00")

# (account, key, what it holds), in the order one remittance closes them
PAYABLES = (
    ("2200", "insurance", "employee insurance withheld"),
    ("2210", "tax", "income tax withheld"),
    ("2220", "employer", "employer insurance share"),
)
KEYS = tuple(key for _code, key, _what in PAYABLES)

# what the three offices are called in an Arabic sentence the person reads: a code would tell them nothing
ARABIC = {"insurance": "التأمينات", "tax": "الضريبة", "employer": "حصة الشركة"}


def _arabic_name(key: str) -> str:
    return ARABIC.get(key, key)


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


def closed_month_message(day: date) -> str:
    """The refusal for a remittance dated in a closed month: it names the month the owner closed."""
    return (f"The accounting month {day.year:04d}-{day.month:02d} of this remittance is closed. "
            f"The owner can reopen it to record this payment.")


def _row(s: StatutorySettlement) -> dict:
    return {"id": s.id, "amount": money_float(D(str(s.amount))), "insurance": money_float(D(str(s.insurance_amount))),
            "tax": money_float(D(str(s.tax_amount))), "employer": money_float(D(str(s.employer_amount))),
            "payment_method": s.payment_method, "reference_no": s.reference_no or "", "notes": s.notes or "",
            "paid_at": s.paid_at.isoformat() if s.paid_at else None, "branch_id": s.branch_id}


def _amount_and_dues(db: Session, payload) -> tuple[Decimal, dict]:
    """The remittance amount once both amount checks pass, and what is still owed per office."""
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
    return amt, due


def _settlement_branch(db: Session, payload, current_user: User) -> Optional[int]:
    """The branch the money moves in: the request's, else the payer's, else the main branch; refused when it is not a branch."""
    branch_id = payload.branch_id or current_user.branch_id
    if branch_id is None:
        main_b = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
        branch_id = main_b.id if main_b else None
    if branch_id is not None and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(404, "branch_not_found", "Branch not found.")
    return branch_id


def _split_as_written(payload, amt: Decimal, due: dict) -> dict:
    """A receipt that names each office's share is used as written: it must add up to the amount and not exceed an office."""
    shares = {k: money_round(D(str(getattr(payload, f"{k}_amount")))) for k in KEYS
              if getattr(payload, f"{k}_amount") is not None}
    parts = {k: shares.get(k, ZERO) for k in KEYS}
    lines_total = sum(parts.values(), ZERO)
    if lines_total != amt:
        apart = abs(amt - lines_total)
        raise ApiError(409, "settlement_split_mismatch",
                       f"The three shares add up to {float(lines_total):.2f} EGP, but the remittance is "
                       f"{float(amt):.2f} EGP: {float(apart):.2f} EGP apart.",
                       detail_ar=f"مجموع الجهات التلاتة {float(lines_total):.2f} جنيه، والمبلغ المورَّد "
                                 f"{float(amt):.2f} جنيه: الفرق {float(apart):.2f} جنيه.")
    for key in KEYS:
        if parts[key] > due[key]:
            raise ApiError(400, "settlement_exceeds_balance",
                           f"The remittance is more than what is still owed on {key} ({float(due[key]):.2f} EGP).",
                           detail_ar=f"المبلغ أكبر من المستحق على {_arabic_name(key)} "
                                     f"({float(due[key]):.2f} جنيه).")
    return parts


def _split_one_office(payload, amt: Decimal, due: dict) -> dict:
    """One amount and no shares: it can only be one office's money, and several offices owed is a question, not a guess."""
    # When exactly one office is owed the money went there and nothing is guessed. When several are owed the order a
    # remittance used to close them in was the defect itself - money paid at the tax office closed the insurance
    # payable first (#1319) - so the request is refused with what each office is owed, and the person says how it splits.
    owing = [k for k in KEYS if due[k] > ZERO]
    key = payload.authority
    if key is None:
        if len(owing) != 1:
            spread = "، ".join(f"{_arabic_name(k)} {float(due[k]):.2f}" for k in owing)
            listing = ", ".join(f"{k} {float(due[k]):.2f}" for k in owing)
            raise ApiError(409, "settlement_split_required",
                           f"This remittance covers more than one office. Say how much each: {listing} EGP.",
                           detail_ar=f"التوريد ده بيغطي أكتر من جهة. حدد كل جهة بكام: {spread} جنيه.")
        key = owing[0]
    # one office, one payable: what is owed on this account alone, and nothing moved on the other two
    if due[key] <= ZERO:
        raise ApiError(400, "no_statutory_dues", f"Nothing is owed on {key}: that payable is already settled.",
                       detail_ar=f"مفيش مستحق على {_arabic_name(key)}: الحساب ده اتسدد خلاص.")
    if amt > due[key]:
        raise ApiError(400, "settlement_exceeds_balance",
                       f"The remittance is more than what is still owed on {key} ({float(due[key]):.2f} EGP).",
                       detail_ar=f"المبلغ أكبر من المستحق على {_arabic_name(key)} "
                                 f"({float(due[key]):.2f} جنيه).")
    return {k: (amt if k == key else ZERO) for k in KEYS}


def _split(payload, amt: Decimal, due: dict) -> dict:
    """How the remittance splits across the three payables: as the receipt wrote it, or the one office it names."""
    as_written = any(getattr(payload, f"{k}_amount") is not None for k in KEYS)
    return _split_as_written(payload, amt, due) if as_written else _split_one_office(payload, amt, due)


def record(db: Session, payload, current_user: User) -> dict:
    """Record one payment to the insurance and tax authority and return what is still owed afterwards.

    The split is decided here, from what the request says: the three office shares when they are given (they must add
    up to `amount`), else the one office the request names, else the only office that is owed. An amount that covers
    more than one office and names none is refused with what each office is owed, never spread in account order.

    Refused (400 `settlement_amount_too_small`) below one piaster, (400 `no_statutory_dues`) when nothing is owed,
    (400 `settlement_exceeds_balance`) above what is still owed, (409 `period_closed`) when the day the money moves
    falls in a month the owner closed, (409 `settlement_split_required`) when one amount covers more than one office
    and no shares are given, and (409 `settlement_split_mismatch`) when the shares do not add up to `amount`."""
    with WRITE_LOCK:
        amt, due = _amount_and_dues(db, payload)
        day = payload.paid_on or clock.today()
        assert_expense_day_open(db, day, closed_month_message(day))
        branch_id = _settlement_branch(db, payload, current_user)
        method = (payload.payment_method or "cash").strip().lower()
        drawer = open_drawer_or_none(db, branch_id, current_user) if method == "cash" and branch_id is not None else None
        parts = _split(payload, amt, due)
        paid_at = datetime.combine(day, clock.now().time())
        s = StatutorySettlement(branch_id=branch_id, shift_id=drawer.id if drawer else None, amount=money_for_column(StatutorySettlement.amount, amt),
                                insurance_amount=money_for_column(StatutorySettlement.insurance_amount, parts["insurance"]), tax_amount=money_for_column(StatutorySettlement.tax_amount, parts["tax"]),
                                employer_amount=money_for_column(StatutorySettlement.employer_amount, parts["employer"]), payment_method=method,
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
    cr, st = credited(db), settled(db)
    rows = db.query(StatutorySettlement).order_by(StatutorySettlement.paid_at.desc(), StatutorySettlement.id.desc()).limit(50).all()
    # owed, paid and left per office: the screen shows all three side by side, and the person paying has to see what the
    # month accrued before deciding what to send (#1319)
    return {"payables": [{"code": code, "what": what, "credited": money_float(cr[key]), "settled": money_float(st[key]),
                          "outstanding": money_float(due[key])} for code, key, what in PAYABLES],
            "total_outstanding": money_float(due["total"]), "settlements": [_row(s) for s in rows]}
