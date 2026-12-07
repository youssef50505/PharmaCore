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


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (Index("ix_purchase_orders_supplier_status", "supplier_id", "status"),)

    id = Column(Integer, primary_key=True, index=True)
    po_number = Column(String(60), unique=True, nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    status = Column(String(30), default="pending")  # pending, partial, received, cancelled
    # approved (default) or awaiting_approval: an order above the owner's po_approval_limit waits for an admin before goods can be received
    approval_status = Column(String(20), default="approved", server_default="approved", nullable=False)
    approved_by = Column(Integer, nullable=True)  # user id, no FK so the creator relationship stays unambiguous
    approved_at = Column(DateTime, nullable=True)
    total_amount = Column(Money, default=0.0)
    paid_amount = Column(Money, default=0.0)
    # Input VAT from the supplier invoice (owner-entered, optional). NULL/0 = no input VAT, the common case
    # (many medicines are zero-rated or exempt). Unit costs are entered NET of this tax, so the supplier is
    # owed the received value PLUS the tax. Booked as a 2100 debit on the first receipt day (issue 242).
    tax_amount = Column(Money, nullable=True)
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
    # what quantity_ordered counts: a purchase order is placed and received in boxes, and a supplier credit note has
    # always carried boxes, so the line records it explicitly instead of leaving the number to be read as strips
    unit = Column(String(10), nullable=False, server_default="box", default="box")
    quantity_received = Column(Integer, default=0)
    # required: an order line is the liability itself (po_received_value builds the payable on it), so an order cannot
    # be placed at a price nobody knows. The price a supplier sets at delivery is a separate change (#1868)
    unit_cost = Column(Price, nullable=False)
    batch_number = Column(String(80), default="")
    manufacture_date = Column(Date, nullable=True)
    expiry_date = Column(Date, nullable=True)

    purchase_order = relationship("PurchaseOrder", back_populates="items")
    medicine = relationship("Medicine")


class SupplierPrice(Base):
    """What a supplier quotes for a medicine (price list): unit price, delivery lead time and minimum order."""
    __tablename__ = "supplier_prices"
    __table_args__ = (
        Index("uq_supplier_prices_supplier_medicine", "supplier_id", "medicine_id", unique=True),
    )

    id = Column(Integer, primary_key=True, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    unit_price = Column(Price, nullable=False)
    lead_days = Column(Integer, default=0, nullable=False)
    min_order_qty = Column(Integer, default=1, nullable=False)
    updated_by = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=local_now)

    supplier = relationship("Supplier")
    medicine = relationship("Medicine")


class SupplierPayment(Base):
    __tablename__ = "supplier_payments"
    __table_args__ = (Index("ix_supplier_payments_supplier_paid", "supplier_id", "paid_at"),)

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
    shift_id = Column(Integer, nullable=True, index=True)  # which drawer (NULL on rows written before drawers existed)
    paid_at = Column(DateTime, default=local_now)

    supplier = relationship("Supplier")


class SupplierCreditNote(Base):
    """Credit note for stock returned to a supplier. Reduces what we owe; any excess stays as unapplied credit."""
    __tablename__ = "supplier_credit_notes"
    __table_args__ = (Index("ix_supplier_credit_notes_supplier", "supplier_id"),)

    id = Column(Integer, primary_key=True, index=True)
    credit_number = Column(String(40), unique=True, nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id"), nullable=False)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    purchase_order_id = Column(Integer, ForeignKey("purchase_orders.id"), nullable=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=True)
    quantity = Column(Integer, default=0)
    # what `quantity` counts: a whole box or a single tablet. A lot left as loose tablets can be returned too, and
    # "25" alone would not say which it was. Every note written before this column existed counted boxes.
    unit = Column(String(10), default="box", server_default="box", nullable=False)
    amount = Column(Money, nullable=False)
    # The VAT share of the goods that came back. The receipt books the order's tax as a 2100 debit and adds it to the
    # payable (ledger.py, purchases_service.py), so a return has to give its share back on both. Notes written before
    # this column existed carry 0 and keep reading exactly as they did.
    tax_amount = Column(Money, default=0.0, server_default="0")
    applied_amount = Column(Money, default=0.0)
    reason = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)

    supplier = relationship("Supplier")
