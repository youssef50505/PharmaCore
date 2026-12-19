"""Close a finished accounting month. A closed month's expenses are frozen (409 `period_closed`) and its figures are
kept as they were. Only whole months that are over can be closed (409 `month_not_finished`). Reopen needs a reason and
is audited. Sales cannot be back-dated and supplier payments are dated when paid, so expenses are the records the owner
or staff can still place in an old month. Cash-outs and stock write-offs are dated today, which is never a closed month."""
import json
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import AccountingPeriodClose, Shift, User
from app.modules.finance import ledger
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
    """409 `period_closed` when `day` falls in a closed month. `message` says what the owner can do for this action.

    `None` means today, never "skip". The guard used to pass on `None`, so a caller that had no date to hand it looked
    guarded and was not: the first receipt on an order sent `None` and wrote into a closed month (#2145). A guard that
    waves through the empty case is worse than no guard, because it reassures."""
    day = day or clock.today()
    if db.query(AccountingPeriodClose.month).filter(AccountingPeriodClose.month == f"{day.year:04d}-{day.month:02d}").first():
        raise ApiError(409, "period_closed", message or "This accounting month is closed. Reopen it (with a reason) before changing it.")


def period_summary(db: Session, first: date, next_first: date) -> dict:
    """The month's figures as `close_month` stores them: revenue, tax, cogs, the ledger's net income and both totals.

    Public because a month closed before the freeze existed is frozen by `scripts/backfill_period_journal.py` with the
    same figures the close would compute today: a second implementation of them would drift from this one, and the two
    would then disagree about the same month."""
    last = next_first - timedelta(days=1)
    tb = ledger.trial_balance(ledger.journal(db, first, last))
    t = totals(sale_effects(db, datetime.combine(first, datetime.min.time()), datetime.combine(next_first, datetime.min.time())))
    # The three figures the VAT return is filed on, frozen with the month (#1889). Only the output tax used to be kept
    # (as `tax_net`), so a rule fix that moved the input VAT left the filed return saying one thing and today's
    # calculation another, with nothing to compare them against.
    vat = ledger.vat_figures(db, first, last)
    return {"revenue": money_float(t["revenue"]), "tax_net": money_float(t["tax"]), "cogs": money_float(t["cogs"]),
            "net_income": tb["net_income"], "total_debit": tb["total_debit"], "total_credit": tb["total_credit"],
            "output_vat": money_float(vat["output_vat"]), "input_vat": money_float(vat["input_vat"]),
            "net_vat_payable": money_float(vat["net_vat_payable"])}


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
        row = AccountingPeriodClose(month=month, closed_by=user.id, note=(note or "")[:255], summary=json.dumps(period_summary(db, first, next_first)))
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
