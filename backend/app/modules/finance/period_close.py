"""Close a finished accounting month. A closed month's expenses are frozen (409 `period_closed`) and its figures are
kept as they were. Only whole months that are over can be closed (409 `month_not_finished`). Reopen needs a reason and
is audited. Sales cannot be back-dated and supplier payments are dated when paid, so expenses are the records the owner
or staff can still place in an old month. Cash-outs and stock write-offs are dated today, which is never a closed month."""
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import AccountingPeriodClose, Customer, Shift, Supplier, User
from app.modules.finance import ledger
from app.modules.finance.vat import SNAPSHOT_KEYS, vat_figures
from app.modules.finance.accounting import sale_effects, totals
from app.shared.services import D, money_float


def month_bounds(month: str) -> tuple[date, date]:
    """(first day of the month, first day of the next month)."""
    try:
        if len(month) != 7 or month[4] != "-":
            raise ValueError
        y, m = int(month[:4]), int(month[5:7])
        return date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1)
    except ValueError:
        raise ApiError(400, "month_invalid", "Invalid month.")


def assert_expense_day_open(db: Session, day: Optional[date], message: Optional[str] = None) -> None:
    """409 `period_closed` when `day` falls in a closed month. `message` says what the owner can do for this action."""
    if day and db.query(AccountingPeriodClose.month).filter(AccountingPeriodClose.month == f"{day.year:04d}-{day.month:02d}").first():
        raise ApiError(409, "period_closed", message or "This accounting month is closed. Reopen it (with a reason) before changing it.")


def _summary(db: Session, first: date, next_first: date) -> dict:
    last = next_first - timedelta(days=1)
    tb = ledger.trial_balance(ledger.journal(db, first, last))
    t = totals(sale_effects(db, datetime.combine(first, datetime.min.time()), datetime.combine(next_first, datetime.min.time())))
    # the VAT report is filed with the tax authority, so the month's figures for it are frozen with the rest: without
    # this the report kept recomputing from the movements, and a later code fix or a late row changed a number that had
    # already been filed (issue 1889)
    vat = vat_figures(db, f"{first.year:04d}-{first.month:02d}")
    # the trial balance itself, not only its totals: the ledger report prints one row per account, so a closed month
    # that kept only the totals could still show different rows for the same month a year later
    # the profit and loss is what the accountant files, so its figures are frozen with the rest (issue 1889). Imported
    # here, not at the top: the analytics module reads the ledger, and the ledger reads this one.
    from app.modules.analytics.report_extras_service import pl_figures

    pl = pl_figures(db, f"{first.year:04d}-{first.month:02d}")
    receivables = sum((D(c.debt_balance) for c in db.query(Customer).all()), Decimal("0"))
    payables = sum((D(s.balance_due) for s in db.query(Supplier).all()), Decimal("0"))
    return {"revenue": money_float(t["revenue"]), "tax_net": money_float(t["tax"]), "cogs": money_float(t["cogs"]),
            "net_income": tb["net_income"], "total_debit": tb["total_debit"], "total_credit": tb["total_credit"],
            "vat": {k: vat[k] for k in SNAPSHOT_KEYS if k in vat},
            "ledger": tb,
            # what the company is owed and owes at the month's end: the balances a closed month's statements start from
            "balances": {"receivables": money_float(receivables), "payables": money_float(payables)},
            "pl": pl}


def _correction(db: Session, month: str, summary: dict) -> Optional[dict]:
    """A closed month keeps the figures it was closed with; this never rewrites them.

    The profit and loss used to read sales and the Expense table only, so a drawer shortage or overage - booked
    to 6600/4700 in the ledger - was missing from its net. A month closed before that was fixed stores the wrong
    net. When the ledger now says something else, say so beside the stored figure and leave the row alone."""
    stored = summary.get("net_income")
    if stored is None:
        return None
    first, next_first = month_bounds(month)
    last = next_first - timedelta(days=1)
    v = ledger.drawer_variance(db, first, last)
    if v["net"] == 0:
        return None  # no drawer variance that month: nothing to correct, and no noise on a healthy month
    ledger_net = ledger.trial_balance(ledger.journal(db, first, last))["net_income"]
    if ledger_net == stored:
        return None
    return {"reason": "the drawer variance was not in the profit and loss when this month was closed",
            "variance_shortage": money_float(v["shift_shortage"] + v["handover_shortage"]),
            "variance_overage": money_float(v["shift_overage"] + v["handover_overage"]),
            "stored_net_income": stored, "ledger_net_income": ledger_net,
            "delta": money_float(D(str(ledger_net)) - D(str(stored)))}


def _out(db: Session, r: AccountingPeriodClose) -> dict:
    summary = json.loads(r.summary) if r.summary else {}
    out = {"month": r.month, "closed_at": r.closed_at.isoformat() if r.closed_at else None, "closed_by": r.closed_by,
           "note": r.note or "", "summary": summary}
    correction = _correction(db, r.month, summary)
    if correction:
        out["correction"] = correction
    return out


def list_closes(db: Session) -> list[dict]:
    return [_out(db, r) for r in db.query(AccountingPeriodClose).order_by(AccountingPeriodClose.month.desc()).all()]


def close_month(db: Session, user: User, month: str, note: str) -> dict:
    with WRITE_LOCK:  # one close at a time: the loser of a race gets period_already_closed, never a 500
        first, next_first = month_bounds(month)
        if next_first > clock.today():  # the month is over once the 1st of the next month has come
            raise ApiError(409, "month_not_finished", "This month is not over yet. Close it after its last day.")
        if db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == month).first():
            raise ApiError(409, "period_already_closed", "This month is already closed.")
        # a shift that opened in (or before) the closing month and is still open keeps booking into it:
        # its sales, expenses and drawer variance belong to the month being frozen. Close it first.
        open_shift = (
            db.query(Shift)
            .filter(Shift.status == "open", Shift.opened_at < datetime.combine(next_first, datetime.min.time()))
            .order_by(Shift.opened_at)
            .first()
        )
        if open_shift:
            raise ApiError(
                409,
                "period_close_open_shift",
                f"وردية رقم {open_shift.id} لسه مفتوحة من {open_shift.opened_at.date().isoformat()}؛ اقفلها الأول قبل قفل الشهر. "
                f"(Shift #{open_shift.id} is still open since {open_shift.opened_at.date().isoformat()}; close it before closing the month.)",
            )
        row = AccountingPeriodClose(month=month, closed_by=user.id, note=(note or "")[:255], summary=json.dumps(_summary(db, first, next_first)))
        db.add(row)
        log_audit(db, "PERIOD_CLOSED", "accounting_period", month, f"closed {month}", user=user)
        db.commit()
        return _out(db, row)


def reopen_month(db: Session, user: User, month: str, reason: str) -> dict:
    month_bounds(month)
    if not (reason or "").strip():
        raise ApiError(400, "period_reopen_reason_required", "Give a reason for reopening the month.")
    row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == month).first()
    if not row:
        raise ApiError(404, "period_not_closed", "This month is not closed.")
    db.delete(row)
    log_audit(db, "PERIOD_REOPENED", "accounting_period", month, f"reopened {month}: {reason.strip()[:200]}", user=user, severity="warning")
    db.commit()
    return {"month": month, "reopened": True}


def closed_month_of(date_from: date, date_to: date, branch_id: Optional[int]) -> Optional[str]:
    """The month this range covers when it is exactly one whole month and no branch is named, else None.

    A close is a whole pharmacy's month: a range that is part of a month, or one branch's view of it, is a different
    question and is answered from the movements."""
    if branch_id or date_from.day != 1:
        return None
    month = f"{date_from.year:04d}-{date_from.month:02d}"
    first, next_first = month_bounds(month)
    last = next_first - timedelta(days=1)
    return month if date_from == first and date_to == last else None


def closed_figures(db: Session, month: Optional[str], key: str):
    """What a closed month kept for one report, or None when the month is open or was closed before it was kept."""
    if not month:
        return None
    row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == month).first()
    if not row or not row.summary:
        return None
    return json.loads(row.summary).get(key)


def closed_at(db: Session, month: str) -> Optional[str]:
    row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == month).first()
    return row.closed_at.isoformat() if row and row.closed_at else None
