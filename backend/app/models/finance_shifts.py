from datetime import datetime
from sqlalchemy import (
    UniqueConstraint,
    Column,
    Integer,
    String,
    Float,
    Numeric,
    Boolean,
    Date,
    DateTime,
    Text,
    ForeignKey,
    CheckConstraint,
    Index,
    event,
    text,
)
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import relationship
from app.core.database import Base
from app.core import clock
from app.core import db_constraints
from app.models.base import Money, Price, local_now


class Expense(Base):
    __tablename__ = "expenses"
    __table_args__ = (*db_constraints.value_checks("expenses"),)

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    shift_id = Column(Integer, nullable=True, index=True)  # the drawer the cash came out of (NULL: not tied to a drawer)
    category = Column(String(60), nullable=False)
    description = Column(String(255), nullable=False)
    amount = Column(Money, nullable=False)
    payment_method = Column(String(40), default="cash")
    expense_date = Column(Date, default=clock.today, index=True)
    reference_no = Column(String(80), default="")
    recorded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True, index=True)
    created_at = Column(DateTime, default=local_now)

    branch = relationship("Branch")
    recorder = relationship("User")


class Register(Base):
    """A cash drawer in a branch. A branch can run one drawer or several at the same time (two counters, a
    night window); each open shift belongs to exactly one register, so the drawers never share a cash count.
    A branch that never adds a register keeps working: it gets one called "Main"."""
    __tablename__ = "registers"
    __table_args__ = (
        Index("uq_registers_branch_name", "branch_id", "name", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    name = Column(String(60), nullable=False, default="Main")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=local_now)

    branch = relationship("Branch")


class Shift(Base):
    """A work shift with its cash drawer. One open shift per register at a time."""
    __tablename__ = "shifts"
    __table_args__ = (
        # At most one open shift per register, enforced by the database (the app checks and locks first).
        Index(db_constraints.REGISTER_SHIFT_INDEX, "register_id", unique=True,
              postgresql_where=text("status = 'open'"), sqlite_where=text("status = 'open'")),
        # A shift written without a register (old rows, hand-written scripts) still cannot double up in a branch.
        Index(db_constraints.SHIFT_INDEX, "branch_id", unique=True,
              postgresql_where=text("status = 'open' AND register_id IS NULL"),
              sqlite_where=text("status = 'open' AND register_id IS NULL")),
        *db_constraints.value_checks("shifts"),
    )

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    register_id = Column(Integer, nullable=True, index=True)  # no FK: SQLite cannot add one without rebuilding the table
    opened_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    opened_at = Column(DateTime, default=local_now, index=True)
    opening_cash = Column(Money, nullable=False, default=0.0)
    closed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    closed_at = Column(DateTime, nullable=True)
    expected_cash = Column(Money, nullable=True)   # worked out by the system at close time
    counted_cash = Column(Money, nullable=True)    # what the person counted in the drawer
    difference = Column(Money, nullable=True)      # counted - expected
    status = Column(String(20), default="open", index=True)  # open, closed
    notes = Column(String(255), default="")
    difference_reason = Column(String(255), default="")  # why the drawer was short or over
    reopened_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    reopened_at = Column(DateTime, nullable=True)
    reopen_reason = Column(String(255), default="")
    # the cash left in the drawer when it was reopened, as the person standing at it stated it. NULL means nobody
    # said: the drawer segment then starts at zero and the shift says the baseline was not counted, because a zero
    # nobody measured must not read on the page like a zero somebody did (#2028)
    reopen_counted_cash = Column(Money, nullable=True)
    # the figures the drawer was counted at, kept when a reopen wipes the live ones: the day sheet an owner
    # reviews shows the count and the variance it was closed on, while the drawer itself is open again
    last_closed_expected_cash = Column(Money, nullable=True)
    last_closed_counted_cash = Column(Money, nullable=True)
    last_closed_difference = Column(Money, nullable=True)
    opened_session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True)
    closed_session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True)

    branch = relationship("Branch")
    register = relationship("Register", primaryjoin="foreign(Shift.register_id) == Register.id", viewonly=True)
    opener = relationship("User", foreign_keys=[opened_by])
    closer = relationship("User", foreign_keys=[closed_by])
    members = relationship("ShiftMember", back_populates="shift", cascade="all, delete-orphan")


class ShiftMember(Base):
    """Staff working in a shift. The opener is the person responsible."""
    __tablename__ = "shift_members"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    is_responsible = Column(Boolean, default=False)

    shift = relationship("Shift", back_populates="members")
    user = relationship("User")


class ShiftHandover(Base):
    """Drawer handover inside an open shift: the outgoing person counts blind, the next person takes responsibility."""
    __tablename__ = "shift_handovers"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"), nullable=False, index=True)
    from_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    to_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    counted_cash = Column(Money, nullable=False, default=0.0)
    expected_cash = Column(Money, nullable=False, default=0.0)  # owner only
    difference = Column(Money, nullable=False, default=0.0)     # owner only
    reason = Column(String(255), default="")
    notes = Column(String(255), default="")
    created_at = Column(DateTime, default=local_now, index=True)

    from_user = relationship("User", foreign_keys=[from_user_id])
    to_user = relationship("User", foreign_keys=[to_user_id])


class CashOutRequest(Base):
    """A drawer cash-out above the owner's threshold. It becomes an Expense only when the owner approves it,
    so nothing pending ever moves the expected cash."""
    __tablename__ = "cash_out_requests"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    category = Column(String(60), nullable=False)
    description = Column(String(255), nullable=False)
    amount = Column(Money, nullable=False)
    reference_no = Column(String(80), default="")
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True)
    status = Column(String(20), default="pending", index=True)  # pending, approved, rejected, cancelled, expired
    decided_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decision_note = Column(String(255), default="")
    expense_id = Column(Integer, ForeignKey("expenses.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=local_now)

    requester = relationship("User", foreign_keys=[requested_by])


class ShiftCorrection(Base):
    """An administrative correction recorded against a closed shift.

    The shift's own figures (expected, counted, difference) are never rewritten. A correction is an additive
    line with its own signed amount, type, reason and author, so a drawer that came out short or over can be
    explained in the books without reopening the shift (reopening unlocks the drawer and erases the count).
    """
    __tablename__ = "shift_corrections"

    id = Column(Integer, primary_key=True, index=True)
    shift_id = Column(Integer, ForeignKey("shifts.id"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    # cash_adjustment, drawer_short, drawer_over, other (validated in the router)
    correction_type = Column(String(40), nullable=False, default="cash_adjustment")
    adjustment_amount = Column(Money, nullable=False, default=0.0)  # signed: positive adds cash, negative removes it
    reason = Column(String(255), nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=local_now, index=True)

    shift = relationship("Shift", foreign_keys=[shift_id])
    creator = relationship("User", foreign_keys=[created_by])


class OpeningBalance(Base):
    """What the shop already had on the day the books start: cash, bank, stock and what it owed suppliers.
    Entered by the owner. A change is a new `version` (old versions stay); the highest version is the one in use."""
    __tablename__ = "opening_balances"
    __table_args__ = (UniqueConstraint("version", "account", name="uq_opening_balance"),)

    id = Column(Integer, primary_key=True, index=True)
    version = Column(Integer, nullable=False, index=True)
    as_of = Column(Date, nullable=False)
    account = Column(String(4), nullable=False)  # ledger account code
    amount = Column(Money, nullable=False, default=0.0)
    note = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)


class PartyOpeningBalance(Base):
    """What one supplier is owed (kind "supplier") or one customer owes (kind "customer") on the day the books start.
    One row per party, ever: posting the same party twice never doubles it. The amount is also added to the party's
    balance (suppliers.balance_due, customers.debt_balance) and to the opening ledger totals 2000 / 1100, so the
    reconciliation matches. Changing it afterwards is only done through the audited correction."""
    __tablename__ = "party_opening_balances"
    __table_args__ = (UniqueConstraint("kind", "party_id", name="uq_party_opening"),)

    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String(10), nullable=False)  # supplier | customer
    party_id = Column(Integer, nullable=False)
    as_of = Column(Date, nullable=False)
    amount = Column(Money, nullable=False, default=0.0)
    note = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)


class AccountingPeriodClose(Base):
    """A finished month the owner closed. While a row exists, expenses dated in that month cannot be added, changed or
    deleted. `summary` keeps the month's figures as they were when it was closed (JSON). Reopening deletes the row and is
    audited with a reason."""
    __tablename__ = "accounting_period_closes"

    month = Column(String(7), primary_key=True)  # "2026-11"
    closed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    closed_at = Column(DateTime, default=local_now)
    note = Column(String(255), default="")
    summary = Column(Text, default="")


class PeriodJournalEntry(Base):
    """One journal entry of a month, stored as the ledger computed it when the month was frozen.

    A closed month must print the figures it was closed with, whatever happens to the rows underneath it. These entries
    are written by `scripts/backfill_period_journal.py`, for a month that was already closed when the script ran, and
    `basis` says how they got there: `backfilled` for every row written so far, `closed` reserved for the entries a
    close would write itself. `close_month` does not write them today - it stores `AccountingPeriodClose.summary`, and
    that is what the reports of a closed month compare against - so a month closed normally has no rows here. Whether
    a close should write the whole journal is the open decision in #1889, and until it is taken the VAT report says
    which figures it cannot compare rather than printing a difference against nothing.

    `lines` is JSON text - `[[account, debit, credit], ...]` - for the same reason `AccountingPeriodClose.summary` is:
    one row per entry, read whole, never queried inside."""
    __tablename__ = "period_journal_entries"

    month = Column(String(7), primary_key=True)  # "2026-11"
    seq = Column(Integer, primary_key=True)  # the entry's place inside the month
    entry_date = Column(Date, nullable=False)
    source = Column(String(32), default="")  # the record the entry came from: sales, purchases, expenses, ...
    memo = Column(String(255), default="")
    lines = Column(Text, default="")
    basis = Column(String(16), nullable=False, default="closed")


class PeriodJournalBackfillLog(Base):
    """One row per run of `scripts/backfill_period_journal.py` and one per month it looked at.

    A freeze that cannot be audited is a number nobody can defend. `action` says what the row is: `run` (the header of
    a run: how many months were looked at, frozen and skipped), `froze` (the month's entries were written), `skipped`
    (the month already had stored entries, so nothing changed) or `difference` (the summary stored at closing and the
    figures computed at freeze time disagree: both are kept here with their delta, instead of one overwriting the
    other). `run_at` is the day the freeze happened, which is what the periods page shows for a backfilled month."""
    __tablename__ = "period_journal_backfill_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(36), nullable=False, index=True)  # groups one run's rows
    run_at = Column(DateTime, nullable=False, default=local_now)
    month = Column(String(7), nullable=True)  # empty on the run header
    action = Column(String(16), nullable=False)
    entry_count = Column(Integer, nullable=True)
    stored_summary = Column(Text, default="")
    computed_summary = Column(Text, default="")
    difference = Column(Text, default="")
    note = Column(String(255), default="")


class StatutorySettlement(Base):
    """One payment to the insurance and tax authority, and the part of it that closed each payable.

    The payroll run credits 2200 (employee insurance withheld), 2210 (income tax withheld) and 2220 (the employer's own
    insurance share). Nothing else debits them, so paying the authority is its own record: `amount` is the money that
    actually left, the three parts are what it closed, and the ledger posts Dr 2200 / Dr 2210 / Dr 2220 for them and
    Cr the drawer or the bank for the total, dated the day the money moved."""
    __tablename__ = "statutory_settlements"
    # The guards are declared here and not in db_constraints.VALUE_CHECKS: revisions 0023 and 0030 read that dict and
    # run before this table exists, so a new table in it breaks every downgrade roundtrip. The table is new, so there is
    # no old data to scan; fresh installs get the CHECKs from create_all and existing ones from revision 0078.
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_statutory_settlements_amount_positive"),
        CheckConstraint("insurance_amount >= 0 AND tax_amount >= 0 AND employer_amount >= 0",
                        name="ck_statutory_settlements_parts_non_negative"),
        Index("ix_statutory_settlements_paid_at", "paid_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True, index=True)
    shift_id = Column(Integer, nullable=True, index=True)  # the drawer the cash left (NULL: a transfer, or no drawer)
    amount = Column(Money, nullable=False)
    insurance_amount = Column(Money, nullable=False, default=0)  # the part that closes 2200
    tax_amount = Column(Money, nullable=False, default=0)  # the part that closes 2210
    employer_amount = Column(Money, nullable=False, default=0)  # the part that closes 2220
    payment_method = Column(String(40), default="cash")
    reference_no = Column(String(80), default="")
    notes = Column(String(255), default="")
    paid_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    paid_at = Column(DateTime, default=local_now)
