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
from .database import Base
from . import clock
from . import db_constraints


# Money is stored as exact NUMERIC (no binary float drift in SQL SUM/compare). asdecimal=False keeps the
# Python side a float, so routers, schemas and the JSON API are unchanged. Totals use 2 decimals, per-unit
# prices and costs 4. Money maths still goes through the Decimal helpers in services.py.
Money = Numeric(14, 2, asdecimal=False)
Price = Numeric(14, 4, asdecimal=False)


def local_now() -> datetime:
    return clock.now()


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
    is_main = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)


class User(Base):
    __tablename__ = "users"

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
    # Session version: tokens carry it as "tv" and a mismatch rejects the token.
    # Bumped when the password changes, so a password change ends every earlier session.
    token_version = Column(Integer, nullable=False, default=0)
    last_login = Column(DateTime, nullable=True)
    # Quick-switch PIN for the shared computer (pbkdf2 hash, never the PIN itself).
    pin_hash = Column(String(255), default="")
    pin_set_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=local_now)

    branch = relationship("Branch")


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


class Supplier(Base):
    __tablename__ = "suppliers"

    id = Column(Integer, primary_key=True, index=True)
    name_en = Column(String(150), nullable=False)
    name_ar = Column(String(150), nullable=False)
    contact_person = Column(String(120), default="")
    phone = Column(String(40), default="")
    email = Column(String(120), default="")
    address = Column(String(255), default="")
    tax_id = Column(String(60), default="")
    payment_terms = Column(String(80), default="Net 30")
    balance_due = Column(Money, default=0.0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)


class Medicine(Base):
    __tablename__ = "medicines"
    __table_args__ = (
        Index("ix_medicines_ingredient_strength", "active_ingredient", "strength"),
    )

    id = Column(Integer, primary_key=True, index=True)
    name_en = Column(String(160), nullable=False, index=True)
    name_ar = Column(String(160), nullable=False, index=True)
    brand_name = Column(String(120), default="")
    active_ingredient = Column(String(180), default="", index=True)
    barcode = Column(String(80), unique=True, nullable=False, index=True)
    category = Column(String(80), default="General", index=True)
    manufacturer = Column(String(120), default="")
    dosage_form = Column(String(60), default="Tablet")
    strength = Column(String(60), default="")
    package_size = Column(String(80), default="")
    purchase_price = Column(Price, nullable=False, default=0.0)
    selling_price = Column(Price, nullable=False, default=0.0)
    min_stock = Column(Integer, default=15)
    storage_requirements = Column(String(160), default="Room temperature (15-25°C)")
    image_url = Column(String(255), default="")
    requires_prescription = Column(Boolean, default=False)
    strips_per_box = Column(Integer, default=1)      # strips in one box (1 = not sold by strip)
    tablets_per_strip = Column(Integer, default=1)   # tablets/capsules in one strip (tablets per box if strips_per_box = 1)
    egs_tax_code = Column(String(60), default="")    # ETA EGS/GS1 tax code (e.g. EG-100001-...)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)
    updated_at = Column(DateTime, default=local_now, onupdate=local_now)

    batches = relationship("MedicineBatch", back_populates="medicine", cascade="all, delete-orphan")


class MedicineImage(Base):
    """Box photo of a medicine, stored as a small data URL (max ~100 KB) so no extra storage service is needed."""
    __tablename__ = "medicine_images"

    medicine_id = Column(Integer, ForeignKey("medicines.id", ondelete="CASCADE"), primary_key=True)
    data_url = Column(Text, nullable=False)
    updated_at = Column(DateTime, default=local_now, onupdate=local_now)


class MedicineBatch(Base):
    __tablename__ = "medicine_batches"
    __table_args__ = (
        CheckConstraint("quantity >= 0", name="ck_batch_quantity_non_negative"),
        Index("ix_batches_branch_status_expiry", "branch_id", "status", "expiry_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=True)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=True)
    batch_number = Column(String(80), nullable=False, index=True)
    manufacture_date = Column(Date, nullable=True)
    expiry_date = Column(Date, nullable=False, index=True)
    quantity = Column(Integer, nullable=False, default=0)
    loose_units = Column(Integer, nullable=False, default=0)  # tablets left from an opened box (0 .. tablets_per_box-1)
    initial_quantity = Column(Integer, nullable=False, default=0)
    purchase_price = Column(Price, nullable=False, default=0.0)
    selling_price = Column(Price, nullable=True)  # Per-batch selling price preservation
    status = Column(String(30), default="active")  # active, expired, disposed, returned
    created_at = Column(DateTime, default=local_now)

    medicine = relationship("Medicine", back_populates="batches")
    branch = relationship("Branch")
    supplier = relationship("Supplier")


class StockMovement(Base):
    __tablename__ = "stock_movements"

    id = Column(Integer, primary_key=True, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    movement_type = Column(String(40), nullable=False)
    quantity_change = Column(Integer, nullable=False)
    unit_cost = Column(Price, default=0.0)
    reference_type = Column(String(40), default="")
    reference_id = Column(Integer, nullable=True)
    reason = Column(String(255), default="")
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True, index=True)
    created_at = Column(DateTime, default=local_now, index=True)

    medicine = relationship("Medicine")
    batch = relationship("MedicineBatch")
    branch = relationship("Branch")
    user = relationship("User")


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id = Column(Integer, primary_key=True, index=True)
    po_number = Column(String(60), unique=True, nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    status = Column(String(30), default="pending")  # pending, partial, received, cancelled
    total_amount = Column(Money, default=0.0)
    paid_amount = Column(Money, default=0.0)
    order_date = Column(Date, default=clock.today)
    expected_date = Column(Date, nullable=True)
    received_date = Column(Date, nullable=True)
    notes = Column(Text, default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)

    supplier = relationship("Supplier")
    branch = relationship("Branch")
    creator = relationship("User")
    items = relationship("PurchaseOrderItem", back_populates="purchase_order", cascade="all, delete-orphan")


class PurchaseOrderItem(Base):
    __tablename__ = "purchase_order_items"
    __table_args__ = (
        Index("ix_po_items_po_id", "purchase_order_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=False)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False)
    quantity_ordered = Column(Integer, nullable=False)
    quantity_received = Column(Integer, default=0)
    unit_cost = Column(Price, nullable=False)
    batch_number = Column(String(80), default="")
    manufacture_date = Column(Date, nullable=True)
    expiry_date = Column(Date, nullable=True)

    purchase_order = relationship("PurchaseOrder", back_populates="items")
    medicine = relationship("Medicine")


class SupplierPayment(Base):
    __tablename__ = "supplier_payments"

    id = Column(Integer, primary_key=True, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=True)
    amount = Column(Money, nullable=False)
    payment_method = Column(String(40), default="bank_transfer")
    reference_no = Column(String(80), default="")
    notes = Column(String(255), default="")
    paid_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True, index=True)  # drawer the cash came from
    paid_at = Column(DateTime, default=local_now)

    supplier = relationship("Supplier")


class SupplierCreditNote(Base):
    """Credit note for stock returned to a supplier. Reduces what we owe; any excess stays as unapplied credit."""
    __tablename__ = "supplier_credit_notes"

    id = Column(Integer, primary_key=True, index=True)
    credit_number = Column(String(40), unique=True, nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=True)
    quantity = Column(Integer, default=0)
    amount = Column(Money, nullable=False)
    applied_amount = Column(Money, default=0.0)
    reason = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)

    supplier = relationship("Supplier")


class Driver(Base):
    __tablename__ = "drivers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(140), nullable=False)
    phone = Column(String(40), default="")
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)


class Customer(Base):
    __tablename__ = "customers"

    id = Column(Integer, primary_key=True, index=True)
    name_en = Column(String(140), nullable=False)
    name_ar = Column(String(140), default="")
    phone = Column(String(40), unique=True, nullable=False, index=True)
    email = Column(String(120), default="")
    address = Column(String(255), default="")
    allergies = Column(String(255), default="")
    chronic_conditions = Column(String(255), default="")
    notes = Column(Text, default="")
    loyalty_points = Column(Integer, default=0)
    debt_balance = Column(Money, default=0.0)
    next_refill_date = Column(Date, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)


class Sale(Base):
    __tablename__ = "sales"
    __table_args__ = (
        Index("ix_sales_branch_status_created", "branch_id", "status", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    invoice_number = Column(String(60), unique=True, nullable=False, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    wallet_fee = Column(Money, default=0.0)  # fee added when paying by Vodafone/Orange Cash
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=True)
    cashier_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True, index=True)  # work session (shared device) that made the sale
    subtotal = Column(Money, nullable=False, default=0.0)
    discount_amount = Column(Money, default=0.0)
    tax_amount = Column(Money, default=0.0)
    total_amount = Column(Money, nullable=False, default=0.0)
    total_cost = Column(Money, default=0.0)
    amount_paid = Column(Money, default=0.0)
    change_amount = Column(Money, default=0.0)
    payment_method = Column(String(40), default="cash")
    status = Column(String(30), default="completed", index=True)
    loyalty_points_earned = Column(Integer, default=0)
    loyalty_points_redeemed = Column(Integer, default=0)
    notes = Column(String(255), default="")
    customer_name = Column(String(140), default="")
    customer_phone = Column(String(40), default="")
    customer_address = Column(String(255), default="")
    order_type = Column(String(20), default="pickup")
    driver_id = Column(Integer, ForeignKey("drivers.id", ondelete="RESTRICT"), nullable=True)
    driver_name = Column(String(140), default="")
    eta_uuid = Column(String(80), default="", index=True)
    eta_status = Column(String(20), default="pending_config")
    created_at = Column(DateTime, default=local_now, index=True)

    branch = relationship("Branch")
    customer = relationship("Customer")
    cashier = relationship("User")
    items = relationship("SaleItem", back_populates="sale", cascade="all, delete-orphan")


class SaleItem(Base):
    __tablename__ = "sale_items"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=False, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    medicine_name_en = Column(String(160), nullable=False)
    medicine_name_ar = Column(String(160), default="")
    batch_number = Column(String(80), default="")
    quantity = Column(Integer, nullable=False)
    unit = Column(String(10), default="box")   # box, or tablet when sold by strip/tablet (quantity is then in tablets)
    unit_price = Column(Price, nullable=False)
    unit_cost = Column(Price, default=0.0)
    discount_amount = Column(Money, default=0.0)
    line_total = Column(Money, nullable=False)

    sale = relationship("Sale", back_populates="items")
    medicine = relationship("Medicine")
    batch = relationship("MedicineBatch")
    return_items = relationship("SaleReturnItem", back_populates="sale_item")


class SaleReturn(Base):
    """A return on an invoice. It can cover only some of the items or only some of the quantity."""
    __tablename__ = "sale_returns"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=True, index=True)  # empty for a stand-alone return invoice
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    refund_method = Column(String(40), default="cash")  # how the money went back (same as the sale payment)
    refund_amount = Column(Money, default=0.0)
    reason = Column(String(255), default="")
    created_at = Column(DateTime, default=local_now, index=True)

    sale = relationship("Sale")
    user = relationship("User")
    items = relationship("SaleReturnItem", back_populates="sale_return", cascade="all, delete-orphan")


class SaleReturnItem(Base):
    __tablename__ = "sale_return_items"

    id = Column(Integer, primary_key=True, index=True)
    return_id = Column(Integer, ForeignKey("sale_returns.id"), nullable=False, index=True)
    sale_item_id = Column(Integer, ForeignKey("sale_items.id"), nullable=True, index=True)  # empty when not tied to an invoice
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    unit = Column(String(10), default="box")
    unit_price = Column(Price, default=0.0)
    quantity = Column(Integer, nullable=False)  # box or tablet, see unit
    amount = Column(Money, default=0.0)

    sale_return = relationship("SaleReturn", back_populates="items")
    sale_item = relationship("SaleItem", back_populates="return_items")
    medicine = relationship("Medicine")


class Expense(Base):
    __tablename__ = "expenses"

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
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


class StockTransfer(Base):
    __tablename__ = "stock_transfers"

    id = Column(Integer, primary_key=True, index=True)
    transfer_number = Column(String(60), unique=True, nullable=False)
    from_branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    to_branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False)
    from_batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    batch_number = Column(String(80), default="")
    expiry_date = Column(Date, nullable=True)
    quantity = Column(Integer, nullable=False)
    status = Column(String(30), default="completed")
    notes = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)

    from_branch = relationship("Branch", foreign_keys=[from_branch_id])
    to_branch = relationship("Branch", foreign_keys=[to_branch_id])
    medicine = relationship("Medicine")
    creator = relationship("User")


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    title_en = Column(String(180), nullable=False)
    title_ar = Column(String(180), nullable=False)
    message_en = Column(String(400), nullable=False)
    message_ar = Column(String(400), nullable=False)
    category = Column(String(40), default="system")
    severity = Column(String(20), default="info")
    is_read = Column(Boolean, default=False)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True)
    created_at = Column(DateTime, default=local_now, index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id", ondelete="RESTRICT"), nullable=True)  # the acting user's branch when it happened
    username = Column(String(60), default="system")
    action = Column(String(80), nullable=False, index=True)
    entity_type = Column(String(60), default="")
    entity_id = Column(String(60), default="")
    details = Column(Text, default="")
    ip_address = Column(String(60), default="127.0.0.1")
    severity = Column(String(20), default="info")
    created_at = Column(DateTime, default=local_now, index=True)


class LoginThrottle(Base):
    __tablename__ = "login_throttle"

    key = Column(String(190), primary_key=True)
    failures = Column(Integer, default=0)
    last_failure = Column(Float, default=0.0)


class RevokedToken(Base):
    """Denylist of access tokens ended by logout, keyed by the token's jti. A row is only needed
    until the token would have expired anyway, so expired rows are purged."""
    __tablename__ = "revoked_tokens"

    jti = Column(String(64), primary_key=True)
    expires_at = Column(Float, nullable=False, index=True)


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
    __table_args__ = (Index("uq_payroll_bonus_user_month", "user_id", "month", unique=True),)


class PayrollMonthLock(Base):
    """A payroll month the owner closed. While a row exists, the month's bonuses cannot change.
    Unlocking deletes the row and is audited with a reason."""
    __tablename__ = "payroll_month_locks"

    month = Column(String(7), primary_key=True)  # "2026-11"
    locked_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    locked_at = Column(DateTime, default=local_now)
    note = Column(String(255), default="")


class IdempotencyKey(Base):
    """A money-moving POST that already ran, so a double submit or a retry replays the stored answer
    instead of recording the payment twice. Scoped per user; rows expire (expires_at)."""
    __tablename__ = "idempotency_keys"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, nullable=False)
    key = Column(String(120), nullable=False)
    method = Column(String(8), default="POST")
    path = Column(String(200), nullable=False)
    body_hash = Column(String(64), nullable=False)
    status_code = Column(Integer, nullable=True)  # null while the first request is still running
    response_body = Column(Text, nullable=True)
    content_type = Column(String(80), default="application/json")
    created_at = Column(DateTime, default=local_now)
    expires_at = Column(DateTime, nullable=False, index=True)

    __table_args__ = (Index("uq_idempotency_user_key", "user_id", "key", unique=True),)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key = Column(String(80), primary_key=True)
    value = Column(Text, default="")



class Shift(Base):
    """A work shift with its cash drawer. One open shift per branch at a time."""
    __tablename__ = "shifts"
    __table_args__ = (
        # At most one open shift per branch, enforced by the database (the app checks and locks first).
        Index(db_constraints.SHIFT_INDEX, "branch_id", unique=True,
              postgresql_where=text("status = 'open'"), sqlite_where=text("status = 'open'")),
    )

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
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
    opened_session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True)
    closed_session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True)

    branch = relationship("Branch")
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


class EmployeeAdvance(Base):
    """Money advanced to an employee, repaid in monthly installments through payroll. Owner only."""
    __tablename__ = "employee_advances"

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


class ShortageRequest(Base):
    """Out-of-stock / shortage demand log (سجل النواقص) with customer callback tracking."""
    __tablename__ = "shortage_requests"

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=True)
    item_name = Column(String(160), nullable=False)
    customer_name = Column(String(140), default="")
    customer_phone = Column(String(40), default="")
    requested_qty = Column(Integer, default=1, nullable=False)
    notes = Column(String(255), default="")
    status = Column(String(20), default="open", index=True)  # open, ordered, fulfilled, cancelled
    recorded_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    session_id = Column(Integer, ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True, index=True)
    created_at = Column(DateTime, default=local_now, index=True)
    fulfilled_at = Column(DateTime, nullable=True)

    branch = relationship("Branch")
    medicine = relationship("Medicine")
    recorder = relationship("User", foreign_keys=[recorded_by])


def _rota_constraint_ddl(target, connection, **kw):
    """Fresh PostgreSQL 14+ installs get the no-overlap constraint at table creation (existing ones use the migration)."""
    if db_constraints.pg_supports_rota_constraint(connection):
        connection.exec_driver_sql(db_constraints.ROTA_ADD_SQL)


event.listen(RotaEntry.__table__, "after_create", _rota_constraint_ddl)


def _trgm_search_ddl(target, connection, **kw):
    """Fresh PostgreSQL installs get the search indexes once both tables exist (existing ones use migration 0006)."""
    if connection.dialect.name == "postgresql":
        from . import search_indexes
        names = set(sa_inspect(connection).get_table_names())
        if set(search_indexes.TRGM_COLUMNS) <= names:
            search_indexes.create_all(connection)


event.listen(Base.metadata, "after_create", _trgm_search_ddl)
