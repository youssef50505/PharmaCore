"""One guard for every row that can move the ledger.

The journal is derived (`app/modules/finance/ledger.py` builds it from the source tables), so no single function
writes an accounting entry: the one place every write passes through is the ORM flush. `MONEY_ROWS` lists every
table the journal reads, the column that says which day the row is booked on, and the money columns. A new row, a
deleted row, or an edit that changes the booked day or a money column is refused when that day falls inside a
closed accounting month. The refusal is a domain error (`ClosedPeriodWrite`); the API layer turns it into
409 `period_closed`, so the guard stays out of the HTTP layer and out of every route.

Adding a money table tomorrow: add it to `MONEY_ROWS`. `tests/test_closed_period_guard.py` fails until you do.
"""
from datetime import date, datetime

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session


class ClosedPeriodWrite(Exception):
    """A write that would change a month the owner has closed."""

    def __init__(self, table: str, month: str, day: date):
        self.table, self.month, self.day = table, month, day
        super().__init__(f"{table} dated {day.isoformat()} belongs to the closed month {month}")


# table -> (booked day column, every date column, every money column)
# The booked column is the day the journal books the row on; the other two tuples exist so the coverage test can
# notice a column that nobody thought about.
MONEY_ROWS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "sales": ("created_at", ("created_at", "delivered_at"),
              ("subtotal", "discount_amount", "tax_amount", "total_amount", "total_cost", "amount_paid",
               "change_amount", "wallet_fee", "refund_debt_cancelled", "delivery_collected")),
    "sale_returns": ("created_at", ("created_at",),
                     ("refund_amount", "tax_amount", "company_part", "debt_part")),
    "stock_movements": ("created_at", ("created_at",), ("unit_cost", "unit_cost_per_tablet")),
    "delivery_remittances": ("created_at", ("created_at",), ("amount",)),
    "purchase_orders": ("received_date", ("order_date", "expected_date", "received_date", "approved_at", "created_at"),
                        ("total_amount", "paid_amount", "tax_amount")),
    "supplier_payments": ("paid_at", ("paid_at",), ("amount",)),
    "supplier_credit_notes": ("created_at", ("created_at",), ("amount", "tax_amount", "applied_amount")),
    "customer_payments": ("created_at", ("created_at",), ("amount",)),
    "claim_settlements": ("created_at", ("created_at",), ("amount",)),
    "expenses": ("expense_date", ("expense_date", "created_at"), ("amount",)),
    "employee_advances": ("advance_date", ("advance_date", "created_at"), ("amount",)),
    "statutory_settlements": ("paid_at", ("paid_at",), ("amount", "insurance_amount", "tax_amount", "employer_amount")),
    "shifts": ("closed_at", ("opened_at", "closed_at", "reopened_at"),
               ("opening_cash", "expected_cash", "counted_cash", "difference", "last_closed_expected_cash",
                "last_closed_counted_cash", "last_closed_difference")),
    "shift_handovers": ("created_at", ("created_at",), ("counted_cash", "expected_cash", "difference")),
    "cash_out_requests": ("created_at", ("created_at", "decided_at"), ("amount",)),
    "opening_balances": ("as_of", ("as_of", "created_at"), ("amount",)),
    "party_opening_balances": ("as_of", ("as_of", "created_at"), ("amount",)),
}


def _as_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return None


def _month_of(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _has_python_default(obj, column: str) -> bool:
    """A column with a Python-side default is filled during this same flush: NULL means "now", not "no day"."""
    col = obj.__table__.columns.get(column)
    return col is not None and col.default is not None and getattr(col.default, "is_callable", False)


def _booked_day(obj, column: str) -> date | None:
    day = _as_date(getattr(obj, column, None))
    if day is None and _has_python_default(obj, column):
        from app.core import clock
        day = clock.today()
    return day


def closed_months(session: Session) -> set[str]:
    """Closed months, read once per session. A close or reopen in this session drops the cache."""
    cached = session.info.get("closed_months")
    if cached is None:
        from app.models import AccountingPeriodClose
        cached = {month for (month,) in session.query(AccountingPeriodClose.month).all()}
        session.info["closed_months"] = cached
    return cached


def _refuse(obj, day: date, months: set[str]) -> None:
    if day is None:
        return
    month = _month_of(day)
    if month in months:
        raise ClosedPeriodWrite(getattr(obj, "__tablename__", "?"), month, day)


def _check_new(obj, months: set[str]) -> None:
    entry = MONEY_ROWS.get(getattr(obj, "__tablename__", ""))
    if entry is None:
        return
    booked = entry[0]
    _refuse(obj, _booked_day(obj, booked), months)


def _check_deleted(obj, months: set[str]) -> None:
    entry = MONEY_ROWS.get(getattr(obj, "__tablename__", ""))
    if entry is None:
        return
    booked = entry[0]
    _refuse(obj, _as_date(getattr(obj, booked, None)), months)


def _check_changed(obj, months: set[str]) -> None:
    entry = MONEY_ROWS.get(getattr(obj, "__tablename__", ""))
    if entry is None:
        return
    booked, _, money = entry
    state = inspect(obj)
    touched = False
    for column in (booked, *money):
        history = state.attrs[column].history
        if history.has_changes():
            touched = True
            for old in history.deleted:
                _refuse(obj, _as_date(old), months)  # moving a row out of a closed month changes it too
    if touched:
        _refuse(obj, _booked_day(obj, booked), months)


@event.listens_for(Session, "before_flush")
def _refuse_writes_into_a_closed_month(session, flush_context, instances):
    closing = [o for o in (*session.new, *session.deleted)
               if getattr(o, "__tablename__", "") == "accounting_period_closes"]
    if closing:  # a close or a reopen in this flush: the next flush must read the months again
        session.info.pop("closed_months", None)
    months = closed_months(session)
    if not months:
        return
    for obj in session.new:
        _check_new(obj, months)
    for obj in session.deleted:
        _check_deleted(obj, months)
    for obj in session.dirty:
        if obj in session.deleted:
            continue
        _check_changed(obj, months)
