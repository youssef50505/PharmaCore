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


class Driver(Base):
    __tablename__ = "drivers"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(140), nullable=False)
    phone = Column(String(40), default="")
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)  # login that works as this driver
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (*db_constraints.value_checks("customers"),)

    id = Column(Integer, primary_key=True, index=True)
    name_en = Column(String(140), nullable=False)
    name_ar = Column(String(140), default="")
    # Not unique: one family often gives the pharmacy one number (a father and his son share a line). The
    # index is for the lookup; whether a second customer may use the number is the service's warning to give.
    phone = Column(String(40), nullable=False, index=True)
    phone_key = Column(String(40), nullable=False, default="", server_default="", index=True)  # phone as digits, one shape
    email = Column(String(120), default="")
    address = Column(String(255), default="")
    allergies = Column(String(255), default="")
    chronic_conditions = Column(String(255), default="")
    notes = Column(Text, default="")
    loyalty_points = Column(Integer, default=0)
    debt_balance = Column(Money, default=0.0)
    credit_limit = Column(Money, nullable=True)  # NULL = unlimited credit (the default: nothing changes)
    next_refill_date = Column(Date, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)


@event.listens_for(Customer, "before_insert")
@event.listens_for(Customer, "before_update")
def _keep_phone_key(mapper, connection, target):
    """The digits of the number, kept on the row: written by the model so a seed, an import and the API all
    agree on what "the same number" means."""
    from app.shared.search import phone_key  # local import: this module stays importable without the service layer

    target.phone_key = phone_key(target.phone or "")


class Sale(Base):
    __tablename__ = "sales"
    __table_args__ = (
        Index("ix_sales_branch_status_created", "branch_id", "status", "created_at"),
        Index("ix_sales_customer_created", "customer_id", "created_at"),
        # the delivery queue asks for one branch's open delivery orders, refreshed after every action
        Index("ix_sales_branch_order_type_delivery_status", "branch_id", "order_type", "delivery_status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    invoice_number = Column(String(60), unique=True, nullable=False, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    wallet_fee = Column(Money, default=0.0)  # fee added when paying by Vodafone/Orange Cash
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    shift_id = Column(Integer, nullable=True, index=True)  # the drawer that took the money (NULL on rows written before registers)
    refund_shift_id = Column(Integer, nullable=True, index=True)  # drawer that paid a whole-invoice refund (NULL on older rows)
    refund_debt_cancelled = Column(Money, nullable=True)  # debt a whole-invoice refund cancelled (credit unpaid / door shortfall; NULL on older rows)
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
    delivery_status = Column(String(20), nullable=False, default="", server_default="")  # "" for pickup; assigned/out_for_delivery/delivered/failed/cancelled for delivery
    delivered_at = Column(DateTime, nullable=True)
    delivery_collected = Column(Money, nullable=False, default=0.0, server_default="0")  # cash the driver says he collected from the customer
    cash_at_door = Column(Boolean, nullable=False, default=False, server_default="0")  # the driver collects this invoice's cash; it is drawer cash only when he remits it
    created_at = Column(DateTime, default=local_now, index=True)

    branch = relationship("Branch")
    customer = relationship("Customer")
    cashier = relationship("User")
    items = relationship("SaleItem", back_populates="sale", cascade="all, delete-orphan")
    payments = relationship("SalePayment", back_populates="sale", cascade="all, delete-orphan", order_by="SalePayment.id")
    controlled_dispensing = relationship("ControlledDispensing", primaryjoin="Sale.id == foreign(ControlledDispensing.sale_id)", viewonly=True, order_by="ControlledDispensing.id")
    # the partial returns against this invoice: what came back, how much, and out of which drawer
    returns = relationship("SaleReturn", back_populates="sale", order_by="SaleReturn.id")


class SalePayment(Base):
    """One tender leg of a sale. A single-tender sale has exactly one row; a split sale has one row per leg.
    amount is what the customer handed over on that rail; any excess over amount_due came back as cash change."""
    __tablename__ = "sale_payments"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, index=True)
    method = Column(String(40), nullable=False)  # cash, card, instapay, wallet, credit
    amount = Column(Money, nullable=False)
    created_at = Column(DateTime, default=local_now)

    sale = relationship("Sale", back_populates="payments")


class CustomerPaymentAllocation(Base):
    """Which invoice a customer's payment settled, and how much of it (#2006).

    A payment used to lower `debt_balance` and name only the branch that took the money, so the ledger credited that
    branch's receivable while the invoice belonged to another: the shop's totals were right and every branch's detail
    was wrong, for years. The allocation is the missing link - one row per invoice the payment paid, oldest first,
    in the same order the customer statement shows them."""
    __tablename__ = "customer_payment_allocations"

    id = Column(Integer, primary_key=True, index=True)
    payment_id = Column(Integer, ForeignKey("customer_payments.id", ondelete="CASCADE"), nullable=False, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = Column(Money, nullable=False)
    created_at = Column(DateTime, default=local_now, index=True)


class CustomerPayment(Base):
    """Money a customer paid toward their credit debt. It lowers debt_balance and, when cash, goes into the drawer."""
    __tablename__ = "customer_payments"

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    shift_id = Column(Integer, nullable=True, index=True)  # the drawer that took the money (NULL on older rows)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Money, nullable=False)
    method = Column(String(40), nullable=False, default="cash")  # cash, card, instapay, wallet
    note = Column(String(255), default="")
    idempotency_key = Column(String(120), unique=True, nullable=True)
    created_at = Column(DateTime, default=local_now, index=True)

    customer = relationship("Customer")


class CustomerWriteOff(Base):
    """Debt the owner gave up collecting, with a document behind it (issue #1484).

    A hand edit of `customers.debt_balance` cleared the card and nothing else: the statement could not explain the
    balance any more, 1100 kept carrying a receivable that will never arrive, and the profit never carried the loss.
    This row is the document: the amount, the reason, who gave up on it and when. It is company-wide, not branch-scoped,
    because a customer is not a branch's property and the decision is the owner's, not a branch's.
    """
    __tablename__ = "customer_write_offs"

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=False, index=True)
    amount = Column(Money, nullable=False)
    reason = Column(String(255), nullable=False)
    written_off_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=local_now, index=True)

    customer = relationship("Customer")


class SaleItem(Base):
    __tablename__ = "sale_items"
    __table_args__ = (Index("ix_sale_items_medicine_lower_batch", "medicine_id", text("lower(batch_number)")),)  # recall lot lookup

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=False, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    medicine_name_en = Column(String(160), nullable=False)
    medicine_name_ar = Column(String(160), default="")
    batch_number = Column(String(80), default="")
    quantity = Column(Integer, nullable=False)
    unit = Column(String(10), default="box")   # box, or tablet when sold by strip/tablet (quantity is then in tablets)
    # The pack this line was sold under, recorded at the sale so a later pack correction cannot reprice it:
    # the money side of a return is a share of the tablets the line stands for. 0 = sold before this was recorded.
    tablets_per_box = Column(Integer, nullable=False, default=0, server_default="0")
    tablets_per_strip = Column(Integer, nullable=False, default=0, server_default="0")
    # The unit the cashier rang, the quantity in that unit and the price per that unit, so the slip can print
    # "1 strip (12 tablets) | 18.25 | 18.25" instead of a tablet price that does not multiply out. The tablet basis
    # above is untouched: stock, cost and returns still count tablets. NULL = sold before this was recorded.
    sold_unit = Column(String(10), nullable=True)
    sold_quantity = Column(Numeric(10, 3), nullable=True)
    sold_unit_price = Column(Price, nullable=True)
    # The VAT treatment this line was sold under, snapshotted with the rate and the tax it was charged (#1683): a
    # past invoice explains itself from its own row, never from a medicine that may have been reclassified since.
    # NULL on a line sold before this was recorded - every read path then uses the sale's own stored tax figure.
    tax_treatment = Column(String(8), nullable=True)
    tax_reason_code = Column(String(32), nullable=True)
    tax_note = Column(String(200), nullable=True)
    tax_rate_pct = Column(Numeric(6, 3), nullable=True)
    tax_amount = Column(Money, nullable=True)
    unit_price = Column(Price, nullable=False)
    unit_cost = Column(Price, default=0.0)
    discount_amount = Column(Money, default=0.0)
    line_total = Column(Money, nullable=False)

    sale = relationship("Sale", back_populates="items")
    medicine = relationship("Medicine")
    batch = relationship("MedicineBatch")
    return_items = relationship("SaleReturnItem", back_populates="sale_item")


class DeliveryRemittance(Base):
    """Cash a driver handed over from a delivery he collected at the door. It is the only way that money enters a drawer."""
    __tablename__ = "delivery_remittances"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    shift_id = Column(Integer, nullable=True, index=True)  # the drawer that took the cash (NULL when no drawer was open)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Money, nullable=False)
    note = Column(String(255), default="")
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    created_at = Column(DateTime, default=local_now, index=True)

    sale = relationship("Sale")
    user = relationship("User")


class DeliveryEvent(Base):
    """One step in a delivery order's life: assignment, handover to the driver, delivery, failure, cancellation."""
    __tablename__ = "delivery_events"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, index=True)
    event = Column(String(30), nullable=False)  # assigned, out_for_delivery, delivered, failed, cancelled
    actor_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    driver_id = Column(Integer, ForeignKey("drivers.id", ondelete="RESTRICT"), nullable=True)
    note = Column(String(255), default="")
    amount = Column(Money, nullable=True)  # cash collected, on delivered events
    created_at = Column(DateTime, default=local_now, index=True)

    sale = relationship("Sale")
    actor = relationship("User")
    driver = relationship("Driver")


class SaleReturn(Base):
    """A return on an invoice. It can cover only some of the items or only some of the quantity."""
    __tablename__ = "sale_returns"

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=True, index=True)  # empty for a stand-alone return invoice
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    shift_id = Column(Integer, nullable=True, index=True)  # the drawer the money went back out of (NULL on older rows)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    # the customer the goods came back from, when the till named one: an invoice-less return has no sale to ask
    # (#1711). NULL on a walk-in return and on every row written before the field existed.
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=True, index=True)
    refund_method = Column(String(40), default="cash")  # how the money went back (same as the sale payment)
    refund_amount = Column(Money, default=0.0)
    tax_amount = Column(Money, nullable=True, default=0.0, server_default="0")  # of refund_amount, the VAT handed back
    company_part = Column(Money, nullable=False, default=0.0, server_default="0")  # of refund_amount, the insurer's share (not drawer cash)
    rails = Column(Text, nullable=True)  # JSON {rail: amount}: how a split-tender sale's refund went back per tender (NULL: one rail, refund_method)
    debt_part = Column(Money, nullable=True)  # of refund_amount, the part that cancelled debt (credit unpaid / door shortfall; NULL on older rows)
    reason = Column(String(255), default="")
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)  # a retried submit replays, never refunds twice
    created_at = Column(DateTime, default=local_now, index=True)

    sale = relationship("Sale", back_populates="returns")
    customer = relationship("Customer")
    user = relationship("User")
    items = relationship("SaleReturnItem", back_populates="sale_return", cascade="all, delete-orphan")


class ReturnApprovalRequest(Base):
    """A stand-alone return above the owner's approval limit, waiting for the owner.

    It becomes a SaleReturn only when the owner approves it, so nothing pending moves stock or money. The lines are
    kept as the JSON the till sent, so the approval executes exactly the return the pharmacist asked for."""
    __tablename__ = "return_approval_requests"

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    # the drawer the return was asked at. Without it a shift closes "balanced" while this request still owes the
    # customer money, and the shift that pays it later cannot say the return came from an earlier drawer (#2013).
    # NULL on the rows written before this column existed.
    shift_id = Column(Integer, nullable=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=True, index=True)  # the invoice a sale-linked return is against; NULL for an invoice-less one
    # the customer named on an invoice-less return, so the approval executes the same settlement the pharmacist asked
    # for (a named customer's balance is settled before any cash leaves the drawer, #1711)
    customer_id = Column(Integer, ForeignKey("customers.id"), nullable=True, index=True)
    refund_method = Column(String(40), default="cash")
    reason = Column(String(255), default="")
    lines = Column(Text, nullable=False)  # JSON list of the return lines as the till sent them
    total = Column(Money, nullable=False)  # what leaves the drawer: the whole refund of an invoice-less return, the cash part of a sale-linked one
    # The two figures beside the cash, so the owner signs the whole return and not only the drawer leg (#2041). The
    # limit is on the return's value; the cash is the additional check. NULL on the rows written before this existed.
    refund_value = Column(Money, nullable=True)  # the return's whole value when it was asked for
    debt_cancelled = Column(Money, nullable=True)  # the part of it that settles a customer's balance instead of leaving the drawer
    requested_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    status = Column(String(20), default="pending", index=True)  # pending, approved, rejected
    decided_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decision_note = Column(String(255), default="")
    sale_return_id = Column(Integer, ForeignKey("sale_returns.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=local_now, index=True)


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
    # what the customer paid for this line, fixed when the return is posted: the VAT of a posted return is read from
    # this figure, not from today's split of the bill, so a rule change cannot rewrite a closed day (#1939 follow-up).
    # NULL means the row predates the column: the reader falls back to the split formula for those rows only, and no
    # past row is backfilled - the share it carried was never recorded, and guessing it is the defect this closes.
    paid_share = Column(Money, nullable=True)
    # What condition the goods came back in: sellable, damaged, expired or opened (#2014). A unit that came back
    # opened or expired used to go straight onto the shelf as sellable stock at the same moment its money was
    # refunded, because nothing on the line could say otherwise. NULL is a row written before the column existed;
    # those were all restocked, so a reader treats NULL as sellable and never invents a condition for them.
    condition = Column(String(20), nullable=True)

    sale_return = relationship("SaleReturn", back_populates="items")
    sale_item = relationship("SaleItem", back_populates="return_items")
    medicine = relationship("Medicine")
    # which lot physically came back: the return voucher prints it, so two lines of the same medicine at the same
    # price on different batches stay distinguishable on the paper an inspector reads
    batch = relationship("MedicineBatch")


class HeldInvoice(Base):
    """A cart parked at the till while the customer steps away (to fetch cash, to ask the doctor).

    A hold is a saved cart and nothing else: it never reserves stock and never touches the drawer, the ledger or the
    customer's debt. `payload` keeps the cart exactly as the till sent it and `estimated_total` is what the till
    showed; when the hold is resumed every line is priced again from the catalogue, because the price may have moved
    while the cart waited. A hold belongs to the drawer that parked it, is listed for its branch, can be discarded
    with a reason, and expires (`expires_at`) so yesterday's carts never crowd the till."""
    __tablename__ = "held_invoices"
    __table_args__ = (
        Index("ix_held_invoices_branch_status", "branch_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    shift_id = Column(Integer, nullable=True, index=True)  # the drawer that parked it (no FK: see migration 0039)
    register_id = Column(Integer, nullable=True)
    customer_id = Column(Integer, nullable=True, index=True)
    customer_name = Column(String(140), default="")
    note = Column(String(255), default="")
    payload = Column(Text, nullable=False)  # JSON of the cart as the till sent it (SaleCreate)
    item_count = Column(Integer, nullable=False, default=0)
    estimated_total = Column(Money, nullable=False, default=0.0)  # display only: the sale prices itself when completed
    status = Column(String(12), nullable=False, default="held", index=True)  # held, resumed, discarded, expired
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=local_now, index=True)
    expires_at = Column(DateTime, nullable=True, index=True)
    resumed_at = Column(DateTime, nullable=True)
    resumed_by = Column(Integer, nullable=True)
    discarded_at = Column(DateTime, nullable=True)
    discarded_by = Column(Integer, nullable=True)
    discard_reason = Column(String(255), nullable=True)

    branch = relationship("Branch")
    user = relationship("User", foreign_keys=[created_by])
