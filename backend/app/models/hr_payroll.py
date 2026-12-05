from datetime import datetime
from sqlalchemy import (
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
    UniqueConstraint,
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


class SalaryHistory(Base):
    """One row per salary change (owner-only). The first row is the starting salary (old_salary is null)."""
    __tablename__ = "salary_history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    old_salary = Column(Money, nullable=True)
    new_salary = Column(Money, nullable=False)
    reason = Column(String(255), default="")
    changed_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    changed_at = Column(DateTime, default=local_now)


class Leave(Base):
    """Approved time off for an employee: vacation, sick, permission (hours) or unpaid.
    A leave day is not an absence; the attendance report shows it as leave instead."""
    __tablename__ = "leaves"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    date_from = Column(Date, nullable=False)
    date_to = Column(Date, nullable=False)
    kind = Column(String(20), default="vacation")  # vacation | sick | permission | unpaid
    # "permission" is partial-day: the employee still works that day, just N hours less. NULL for full-day kinds.
    hours = Column(Float, nullable=True)
    note = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)

    user = relationship("User", foreign_keys=[user_id])


class Attendance(Base):
    __tablename__ = "attendance"
    __table_args__ = (
        Index("ix_attendance_user_date", "user_id", "work_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    work_date = Column(Date, default=clock.today)
    check_in = Column(DateTime, nullable=True)
    check_out = Column(DateTime, nullable=True)
    shift_name = Column(String(60), default="Morning")
    status = Column(String(30), default="present")
    notes = Column(String(255), default="")
    # "manual" = the old check-in button; "session" = mirrored from a WorkSession (shared-device mode)
    source = Column(String(12), default="manual")
    session_id = Column(Integer, ForeignKey("work_sessions.id"), nullable=True, index=True)

    user = relationship("User")
    branch = relationship("Branch")


class WorkSession(Base):
    """One continuous counted interval of one person working on a device (shared-device mode).
    Login/unlock/switch-in opens it; logout/lock/switch-out/idle closes it."""
    __tablename__ = "work_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    device_id = Column(String(80), default="default")
    started_at = Column(DateTime, default=local_now, nullable=False, index=True)
    last_activity_at = Column(DateTime, default=local_now, nullable=False)
    ended_at = Column(DateTime, nullable=True)
    counted_end = Column(DateTime, nullable=True)
    status = Column(String(12), default="open", index=True)  # open, locked, closed
    start_reason = Column(String(20), default="login")       # login, switch, unlock
    end_reason = Column(String(20), nullable=True)           # logout, switch, lock, idle_timeout, forgotten, forced, shift_close
    needs_review = Column(Boolean, default=False)

    user = relationship("User")
    branch = relationship("Branch")


class PayrollBonus(Base):
    """Manual monthly bonus the owner adds after reviewing an employee's month. Optional, never automatic."""
    __tablename__ = "payroll_bonuses"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    month = Column(String(7), nullable=False, index=True)  # "2026-11"
    amount = Column(Money, nullable=False, default=0.0)
    note = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)
    updated_at = Column(DateTime, default=local_now, onupdate=local_now)

    user = relationship("User", foreign_keys=[user_id])

    # one bonus row per employee and month: a race between two first saves cannot make a second row
    __table_args__ = (Index("uq_payroll_bonus_user_month", "user_id", "month", unique=True), *db_constraints.value_checks("payroll_bonuses"))


class PayrollMonthLock(Base):
    """A payroll month the owner closed. While a row exists, the month's bonuses cannot change.
    Unlocking deletes the row and is audited with a reason."""
    __tablename__ = "payroll_month_locks"

    month = Column(String(7), primary_key=True)  # "2026-11"
    locked_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    locked_at = Column(DateTime, default=local_now)
    note = Column(String(255), default="")


class PayrollSnapshot(Base):
    """One employee's payroll row as it was when the owner locked the month (the full report row as JSON).
    A month locked again after an unlock gets a new `version`; old versions stay for the record."""
    __tablename__ = "payroll_snapshots"
    __table_args__ = (UniqueConstraint("month", "user_id", "version", name="uq_payroll_snapshot"),)

    id = Column(Integer, primary_key=True, index=True)
    month = Column(String(7), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    version = Column(Integer, nullable=False, default=1)
    data = Column(Text, nullable=False)
    created_at = Column(DateTime, default=local_now)


class EmployeeAdvance(Base):
    """Money advanced to an employee, repaid in monthly installments through payroll. Owner only."""
    __tablename__ = "employee_advances"
    __table_args__ = (*db_constraints.value_checks("employee_advances"),)

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    amount = Column(Money, nullable=False)
    advance_date = Column(Date, nullable=False)
    note = Column(String(255), default="")
    installments = Column(Integer, nullable=False, default=1)
    status = Column(String(12), default="active")  # active, settled, cancelled
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)
    cancel_reason = Column(String(255), default="")
    payment_method = Column(String(40), default="cash")   # how the money left: cash (the drawer) or a bank transfer
    # server_default is SQL, not Python: "false" is a boolean on PostgreSQL too ("0" is an integer there and the
    # CREATE TABLE is refused), and SQLite reads it as false as well
    ledger_booked = Column(Boolean, nullable=False, default=False, server_default=text("false"))  # true: its own cash movement is posted

    user = relationship("User", foreign_keys=[user_id])
    schedule = relationship("AdvanceInstallment", back_populates="advance", order_by="AdvanceInstallment.period, AdvanceInstallment.id")


class AdvanceInstallment(Base):
    __tablename__ = "advance_installments"

    id = Column(Integer, primary_key=True, index=True)
    advance_id = Column(Integer, ForeignKey("employee_advances.id"), nullable=False, index=True)
    period = Column(String(7), nullable=False, index=True)   # YYYY-MM
    amount = Column(Money, nullable=False)
    status = Column(String(10), default="due")               # due, paid, skipped
    skip_reason = Column(String(255), default="")

    advance = relationship("EmployeeAdvance", back_populates="schedule")


class RotaEntry(Base):
    """One weekly recurring work slot for an employee (weekday 0=Monday..6=Sunday, HH:MM times).
    An end time earlier than the start means the shift runs past midnight. Owner edits; employees read their own."""
    __tablename__ = "rota_entries"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    weekday = Column(Integer, nullable=False)
    start_time = Column(String(5), nullable=False)
    end_time = Column(String(5), nullable=False)
    note = Column(String(120), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)

    user = relationship("User", foreign_keys=[user_id])


def _rota_constraint_ddl(target, connection, **kw):
    """Fresh PostgreSQL 14+ installs get the no-overlap constraint at table creation (existing ones use the migration)."""
    if db_constraints.pg_supports_rota_constraint(connection):
        connection.exec_driver_sql(db_constraints.ROTA_ADD_SQL)


event.listen(RotaEntry.__table__, "after_create", _rota_constraint_ddl)


class PayrollPayment(Base):
    """One employee's pay for one locked payroll month, paid through a payroll run. `expense_id` is the salaries expense it
    created, so the profit and loss and the ledger see it. One row per employee and month: a run can be repeated safely."""
    __tablename__ = "payroll_payments"
    __table_args__ = (UniqueConstraint("month", "user_id", name="uq_payroll_payment"),)

    id = Column(Integer, primary_key=True, index=True)
    month = Column(String(7), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    amount = Column(Money, nullable=False)
    payment_method = Column(String(40), default="bank_transfer")
    expense_id = Column(Integer, ForeignKey("expenses.id"), nullable=True)
    paid_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    paid_at = Column(DateTime, default=local_now)
    # What was withheld from this pay, for payments made after migration 0076. NULL (every older payment) means the books
    # carry the net only, exactly as before; the withheld amounts are never filled in afterwards.
    gross_amount = Column(Money, nullable=True)         # pay + bonus
    insurance_withheld = Column(Money, nullable=True)
    tax_withheld = Column(Money, nullable=True)
    advance_booked = Column(Money, nullable=True)       # installments of advances whose own cash movement is posted
    # The employer's own insurance share this pay accrues (migration 0074). NULL on every payment made before it: those
    # accrue nothing, exactly as before, so a closed month keeps its figure.
    employer_insurance = Column(Money, nullable=True)
