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


class SequenceCounter(Base):
    __tablename__ = "sequence_counters"

    name = Column(String(60), primary_key=True)
    current_value = Column(Integer, nullable=False, default=1000)


class Branch(Base):
    __tablename__ = "branches"

    id = Column(Integer, primary_key=True, index=True)
    name_en = Column(String(120), nullable=False)
    name_ar = Column(String(120), nullable=False)
    code = Column(String(30), unique=True, nullable=False)
    address = Column(String(255), default="")
    phone = Column(String(40), default="")
    manager_name = Column(String(120), default="")
    # The branch's own ETA identity (#1727). A branch code and a POS device serial, not one global override in the
    # settings: two branches sharing a serial submit as one device, which is an ETA compliance break.
    eta_branch_code = Column(String(30), nullable=False, default="", server_default="")
    eta_pos_serial = Column(String(100), nullable=False, default="", server_default="", index=True)
    is_main = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (*db_constraints.value_checks("users"),)

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(60), unique=True, nullable=False, index=True)
    full_name_en = Column(String(120), nullable=False)
    full_name_ar = Column(String(120), nullable=False)
    email = Column(String(120), default="")
    phone = Column(String(40), default="")
    password_hash = Column(String(255), nullable=False)
    role = Column(String(30), nullable=False, default="pharmacist")
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True)
    salary = Column(Money, default=0.0)
    # Payroll (owner-only): the monthly salary social insurance is charged on when it differs from the
    # real salary. NULL = insurance on the real gross; an explicit 0 = no insurance for this employee.
    insured_salary = Column(Money, nullable=True)
    # Payroll (owner-only): this employee's employer-share insurance percentage. NULL = use the
    # payroll_insurance_employer_pct setting (the default the owner enters once); an explicit 0 = the employer share
    # is not accrued for this employee and the month's sheet says so (migration 0077).
    insurance_employer_pct = Column(Numeric(5, 2), nullable=True)
    # Fixed monthly allowance (بدل): part of the gross, never deducted, its own line on the payroll sheet.
    # Additive: existing employees start at 0, so no recorded payroll and no net changes.
    allowance = Column(Money, default=0.0)
    shift_schedule = Column(String(120), default="Morning (09:00 - 17:00)")
    # Weekly day off per employee (day name, e.g. "Friday"; comma-separated names allowed). Default Friday.
    weekly_off = Column(String(120), default="Friday")
    # Payroll (owner-editable per employee): monthly hours after which extra hours count
    # as overtime, and the multiplier paid for them (falls back to the day/night default).
    overtime_limit_hours = Column(Float, nullable=True)
    overtime_multiplier = Column(Float, nullable=True)
    is_active = Column(Boolean, default=True)
    # Employment record (owner-only): hire/termination dates and contract terms.
    hire_date = Column(Date, nullable=True)
    termination_date = Column(Date, nullable=True)
    contract_type = Column(String(30), default="")  # permanent | fixed_term | probation | part_time | ""
    contract_end_date = Column(Date, nullable=True)
    contract_notes = Column(String(500), default="")
    # Per-employee permission overrides on top of the role: JSON lists of keys
    # (capabilities like "see_profit" or pages like "page:finance"). Deny beats allow.
    perm_allow = Column(Text, default="[]")
    previous_role = Column(String(30), nullable=True)  # role before the 4-role merge, for reversal
    perm_deny = Column(Text, default="[]")
    # Who placed each deny, as a JSON object {key: user id}. A manager may only take back a deny he
    # placed himself; a key missing here (every deny written before this column existed) reads as
    # "not a manager's", so only the owner can clear it.
    perm_deny_by = Column(Text, default="{}")
    # Session version: tokens carry it as "tv" and a mismatch rejects the token.
    # Bumped when the password changes, so a password change ends every earlier session.
    token_version = Column(Integer, nullable=False, default=0)
    last_login = Column(DateTime, nullable=True)
    # Quick-switch PIN for the shared computer (pbkdf2 hash, never the PIN itself).
    pin_hash = Column(String(255), default="")
    pin_set_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=local_now)

    branch = relationship("Branch")
