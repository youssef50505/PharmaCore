"""One guard for every row that can move the ledger.

The journal is derived (`app/modules/finance/ledger.py` builds it from the source tables), so no single function
writes an accounting entry: the one place every write passes through is the ORM flush. `MONEY_ROWS` lists every
table the journal reads, the column that says which day the row is booked on, and the money columns. A new row, a
deleted row, or an edit that changes the booked day or a money column is refused when that day falls inside a
closed accounting month. The refusal is a domain error (`ClosedPeriodWrite`); the API layer turns it into
409 `period_closed`, so the guard stays out of the HTTP layer and out of every route.

Adding a money table tomorrow: add it to `MONEY_ROWS`. `tests/test_closed_period_guard.py` fails until you do.

Known limit: a Core `update(Model).values(...)` never becomes a dirty object, so this guard cannot see it. Write money
rows through the ORM. `tests/test_core_updates_stay_out_of_the_ledger.py` fails on any Core write that touches a money
column or a table in this map.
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
    "sales": ("created_at", ("created_at", "delivered_at", "refunded_at"),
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


# Columns a money report reads at read time. Changing one of these changes a closed month's figures without touching a
# date or an amount, so the guard treats a change to them exactly like a change to money (#2202: the VAT book filters on
# Sale.status). Read counts measured in app/modules/analytics + app/modules/finance: sale 27, batch 8, shift 6, order 5.
# Columns a money report reads at read time, so a change to one moves a closed month's figures even though the row is not a
# ledger source. Watched STATICALLY (a Core write to one is a red test), not refused at runtime: every ORM writer of these is
# a legitimate flow that must keep working on a row booked in a closed month - a sale from a closed month returned today
# (returns_service.py:775), the rest of a part-received order received today (purchases_service.py:723) - and dating the
# change by the row's own booked day refuses both (measured: 409 period_closed on
# test_return_closed_month_guard::test_a_sale_from_a_closed_month_can_still_be_returned_today and on
# test_closed_month_ledger_writes::test_the_rest_of_a_part_received_order_can_be_recorded_in_an_open_month). The real fix is
# that the report should read the dated event (the return, the receipt) instead of the row's current status.
MEANING_COLUMNS: dict[str, tuple[str, ...]] = {
    "sales": ("status",),
    "shifts": ("status",),
    "purchase_orders": ("status",),
    "medicine_batches": ("status",),  # not a ledger source, so it is dated by its own created_at
    "cash_out_requests": ("status",),  # the daily closing counts a drawer expense only while it is approved
}

EXCLUDED_MEANING_COLUMNS: dict[tuple[str, str], str] = {
    ("sales", "eta_status"): "the tax platform sets it after the month closes; guarding it would pin every invoice in "
                             "a closed month on pending_config forever, and it carries no figure",
    ("sales", "delivery_status"): "changes after the sale and outside the shop's hands, and carries no figure",
    ("eta_outbox", "status"): "the tax platform's send queue: it settles after the month closes, outside the shop's "
                              "hands, and carries no figure",
}


def _has_python_default(obj, column: str) -> bool:
    """A column with a Python-side default is filled during this same flush: NULL means "now", not "no day"."""
    col = obj.__table__.columns.get(column)
    return col is not None and col.default is not None and getattr(col.default, "is_callable", False)


# A money column that only mirrors other, separately dated rows. Changing it today does not write anything into the month
# the row was booked in: the entries the month is built from are the rows it mirrors, and each of those carries its own
# day. Guarded when the row is created or deleted, not when it is changed.
DERIVED_MONEY_COLUMNS: dict[tuple[str, str], str] = {
    ("purchase_orders", "paid_amount"):
        "a running total of the supplier payments; each payment is its own dated row and the journal reads those, never "
        "this mirror (measured: ledger.py has no reference to paid_amount). Paying a November order today must work.",
}


def _booked_day(obj, column: str) -> date | None:
    day = _as_date(getattr(obj, column, None))
    if day is None and _has_python_default(obj, column):
        from app.core import clock
        day = clock.today()
    return day


def closed_months(session: Session, cache: bool = True) -> set[str]:
    """Closed months, read once per session. A close or reopen in this session drops the cache.

    `cache=False` is for the flush that carries the close or reopen itself: the row is still pending in the session,
    so the query cannot see it, and storing that answer would leave the month that was just closed missing from the
    set for the rest of the session - a write dated inside it then passed the guard (measured: close, then an opening
    balance dated in that month, same session, allowed; a fresh session refused it)."""
    cached = session.info.get("closed_months")
    if cached is None:
        from app.models import AccountingPeriodClose
        cached = {month for (month,) in session.query(AccountingPeriodClose.month).all()}
        if cache:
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
    table = getattr(obj, "__tablename__", "")
    entry = MONEY_ROWS.get(table)
    if entry is None:
        return
    booked, _, money = entry
    state = inspect(obj)
    touched = False
    for column in (booked, *money):
        if (table, column) in DERIVED_MONEY_COLUMNS:
            continue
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
    months = closed_months(session, cache=not closing)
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
