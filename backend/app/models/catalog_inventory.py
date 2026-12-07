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
    true,
    ForeignKey,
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


class Medicine(Base):
    __tablename__ = "medicines"
    __table_args__ = (
        Index("ix_medicines_ingredient_strength", "active_ingredient", "strength"),
        Index("uq_medicines_gtin", "gtin", unique=True),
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
    controlled_class = Column(String(20), nullable=False, default="", server_default="")  # '' | narcotic | psychotropic: kept in the controlled-drug register
    # when the medicine was flagged as controlled. NULL = for as long as its history goes (a medicine created already
    # controlled, or one flagged before this column existed). The register starts here: sales made earlier were not
    # controlled dispensing and must not be listed as missing prescriptions.
    controlled_since = Column(DateTime, nullable=True)
    strips_per_box = Column(Integer, default=1)      # strips in one box (1 = not sold by strip)
    tablets_per_strip = Column(Integer, default=1)   # tablets/capsules in one strip (tablets per box if strips_per_box = 1)
    egs_tax_code = Column(String(60), default="")    # ETA EGS/GS1 tax code (e.g. EG-100001-...)
    # VAT treatment of this item (#1683): 'shop' follows the shop's rate, 'exempt' is not taxable supply, 'zero' is
    # taxable at 0% - two different returns, never one 0% column. The reason is a closed set so an auditor reads one
    # of four categories; the note is the owner's reference and is never printed on a receipt.
    # The default is `exempt` because a pharmacy's catalogue is medicines, and medicines are exempt in Egypt (Law
    # 67/2016, ETA 18 Nov 2019, e-invoice T1/V003). A `shop` default was a money defect, not a caution: the moment a
    # shop records its rate, every item nobody classified is taxed at it - the whole catalogue flips to taxable and
    # the monthly return with it. The flag below is what keeps the default from being invisible.
    tax_treatment = Column(String(8), nullable=False, default="exempt", server_default="exempt")
    tax_reason_code = Column(String(32), nullable=False, default="vat_exempt_medicine",
                             server_default="vat_exempt_medicine")
    tax_note = Column(String(200), nullable=False, default="", server_default="")
    # An item created without anyone choosing its treatment gets the exempt default, and is flagged here so the
    # choice is visible instead of silently assumed: the settings screen counts these and the owner clears each one
    # by classifying it. A default that nothing ever surfaces is a guess with a receipt attached.
    # True by default: a row written without anyone naming a treatment is exactly what this flag is for. The
    # constructor below turns it off when the caller named one, so the flag never asks about a decision already made.
    tax_review_needed = Column(Boolean, nullable=False, default=False, server_default=true())
    gtin = Column(String(14), nullable=True)   # GS1 GTIN-14 (zero padded) when the box has one; NULL otherwise
    official_price = Column(Price, nullable=True)           # official public price (سعر الجمهور) from the price list; NULL = never loaded
    official_price_updated_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=local_now)
    updated_at = Column(DateTime, default=local_now, onupdate=local_now)

    def __init__(self, **kwargs):
        """A medicine created without a treatment is exempt, and flagged so the choice is visible.

        The column default answers for the treatment; this answers for the flag, and only the constructor knows
        whether the caller said anything. A caller that names a treatment chose it and is not asked again.
        """
        super().__init__(**kwargs)
        if "tax_review_needed" in kwargs:
            return
        self.tax_review_needed = "tax_treatment" not in kwargs

    batches = relationship("MedicineBatch", back_populates="medicine", cascade="all, delete-orphan")


class CatalogImportRun(Base):
    """One catalog import or price-list update (a preview that was applied). The file itself is not kept: its SHA-256 is."""
    __tablename__ = "catalog_import_runs"

    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String(20), nullable=False, index=True)        # catalog | price_list
    filename = Column(String(200), default="")
    file_sha256 = Column(String(64), nullable=False, index=True)
    options = Column(Text, default="{}")                          # JSON of what the owner chose
    rows_total = Column(Integer, default=0)
    created_count = Column(Integer, default=0)
    updated_count = Column(Integer, default=0)
    unchanged_count = Column(Integer, default=0)
    skipped_count = Column(Integer, default=0)                    # errors + conflicts + unmatched + held
    summary = Column(Text, default="{}")                          # JSON: counts and the first rows that were skipped
    source_label = Column(String(160), default="")               # e.g. "EDA price list 2026-11"
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    username = Column(String(60), default="")
    created_at = Column(DateTime, default=local_now, index=True)


class MedicinePriceHistory(Base):
    """Every change of an official or selling price made by an import: who, when, from which file, old and new."""
    __tablename__ = "medicine_price_history"
    __table_args__ = (Index("ix_price_history_medicine_created", "medicine_id", "created_at"),)

    id = Column(Integer, primary_key=True, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id", ondelete="SET NULL"), nullable=True)
    field = Column(String(30), nullable=False)                    # official_price | selling_price | batch_selling_price
    old_value = Column(Price, nullable=True)
    new_value = Column(Price, nullable=False)
    rule = Column(String(20), default="")                         # set | follows | capped | file
    run_id = Column(Integer, ForeignKey("catalog_import_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    effective_date = Column(Date, nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now, index=True)


class MedicineImage(Base):
    """Box photo of a medicine, stored as a small data URL (max ~100 KB) so no extra storage service is needed."""
    __tablename__ = "medicine_images"

    medicine_id = Column(Integer, ForeignKey("medicines.id", ondelete="CASCADE"), primary_key=True)
    data_url = Column(Text, nullable=False)
    updated_at = Column(DateTime, default=local_now, onupdate=local_now)


class MedicineBatch(Base):
    __tablename__ = "medicine_batches"
    __table_args__ = (
        *db_constraints.value_checks("medicine_batches"),  # quantity >= 0 and loose_units >= 0
        Index("ix_batches_branch_status_expiry", "branch_id", "status", "expiry_date"),
        Index("ix_batches_supplier", "supplier_id"),  # returnable-batches / supplier returns
        # One active batch (same number and expiry) per medicine and branch; a transfer may open the same number with another expiry: the duplicate guard in the service is check-then-insert,
        # so two terminals adding the same batch at once could both pass it and double the stock.
        Index("uq_batch_active_number", "medicine_id", "branch_id", "batch_number", "expiry_date", unique=True,
              postgresql_where=text("status = 'active'"), sqlite_where=text("status = 'active'")),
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
    status = Column(String(30), default="active")  # active, expired, disposed, returned, recalled (quarantined, not sellable)
    created_at = Column(DateTime, default=local_now)

    medicine = relationship("Medicine", back_populates="batches")
    branch = relationship("Branch")
    supplier = relationship("Supplier")


class StockMovement(Base):
    __tablename__ = "stock_movements"
    __table_args__ = (
        Index("ix_stock_movements_reference", "reference_type", "reference_id", "created_at"),
        Index("ix_stock_movements_ledger", "branch_id", "medicine_id", "created_at", "movement_type", "quantity_change"),
    )

    id = Column(Integer, primary_key=True, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    movement_type = Column(String(40), nullable=False)
    # the smallest sellable unit: tablets. One box is `units_per_box` of them (1 for a medicine sold only by box),
    # so a ledger sum is always in one unit and reconciles with a batch (whole boxes x units_per_box + loose tablets).
    quantity_change = Column(Integer, nullable=False)
    # what one box meant when this row was posted. A later pack-size edit must never reinterpret a stored row, and
    # the migration that converted history to base units used this same stamp. NULL only on rows written before it.
    units_per_box = Column(Integer, nullable=True)
    # cost per box as the batch was priced, the same basis on every row; unit_cost_per_tablet is that divided by the
    # pack, and quantity_change is in tablets, so value = quantity_change * unit_cost_per_tablet. cost_basis is 'box'
    # on rows whose unit_cost is known to be per box and NULL on rows from before this (never guessed).
    unit_cost = Column(Price, default=0.0)
    unit_cost_per_tablet = Column(Price, nullable=True)
    cost_basis = Column(String(8), nullable=True)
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


class BatchRecall(Base):
    """A supplier or authority recall of one lot of one medicine. Opening it quarantines the lot in every branch."""
    __tablename__ = "batch_recalls"
    # One open recall per lot, enforced at the database too: the app check cannot see a second worker's insert.
    __table_args__ = (Index("ux_batch_recalls_open_lot", "medicine_id", text("lower(batch_number)"), unique=True,
                            sqlite_where=text("status = 'open'"), postgresql_where=text("status = 'open'")),)

    id = Column(Integer, primary_key=True, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    batch_number = Column(String(80), nullable=False, index=True)
    reason = Column(String(255), default="")
    status = Column(String(20), default="open", nullable=False)  # open, closed
    close_action = Column(String(20), default="")  # release, keep
    created_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=local_now)
    closed_by = Column(Integer, nullable=True)
    closed_at = Column(DateTime, nullable=True)

    medicine = relationship("Medicine")
    items = relationship("BatchRecallItem", back_populates="recall", cascade="all, delete-orphan")


class BatchRecallItem(Base):
    """A batch quarantined by a recall, with the units it held at that moment."""
    __tablename__ = "batch_recall_items"

    id = Column(Integer, primary_key=True, index=True)
    recall_id = Column(Integer, ForeignKey("batch_recalls.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=False)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    quantity = Column(Integer, nullable=False, default=0)
    # tablets, counted apart from the whole units: a customer returning part of a box brings tablets into quarantine
    loose_units = Column(Integer, nullable=False, default=0)

    recall = relationship("BatchRecall", back_populates="items")
    batch = relationship("MedicineBatch")


class StockCount(Base):
    """An open count of one branch's shelves, filled by scanning (for example from a phone). Nothing changes in stock
    until it is applied; applying turns it into a normal stocktake session."""
    __tablename__ = "stock_counts"

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    note = Column(String(255), default="")
    status = Column(String(20), default="open", nullable=False)  # open, awaiting_approval, applied, cancelled
    created_at = Column(DateTime, default=local_now)
    applied_at = Column(DateTime, nullable=True)
    stocktake_session_id = Column(Integer, nullable=True)  # plain int: no second link to the stocktake tables needed
    variance_gross_value = Column(Money, nullable=True)   # sum of |units off| x cost when the count was sent for approval
    approval_reason = Column(String(20), default="")       # value or percent: which limit the count went over
    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    review_note = Column(String(255), default="")

    branch = relationship("Branch")
    lines = relationship("StockCountLine", back_populates="count", cascade="all, delete-orphan")


class StockCountLine(Base):
    __tablename__ = "stock_count_lines"
    __table_args__ = (UniqueConstraint("count_id", "batch_id", name="uq_stock_count_line_batch"),)

    id = Column(Integer, primary_key=True, index=True)
    count_id = Column(Integer, ForeignKey("stock_counts.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=False)
    counted_quantity = Column(Integer, nullable=False, default=0)
    # an opened box holds no whole boxes but still holds tablets, so a line counts both
    loose_quantity = Column(Integer, nullable=False, default=0, server_default="0")
    system_snapshot = Column(Integer, nullable=False, default=0)  # system quantity at the latest scan of this line
    system_snapshot_loose = Column(Integer, nullable=False, default=0, server_default="0")

    count = relationship("StockCount", back_populates="lines")
    batch = relationship("MedicineBatch")


class StockTransfer(Base):
    __tablename__ = "stock_transfers"
    # the transfers page lists status='in_transit' newest-first; without this the read scans the whole transfer history
    __table_args__ = (Index("ix_transfers_status_created", "status", "created_at", "id"),)

    id = Column(Integer, primary_key=True, index=True)
    transfer_number = Column(String(60), unique=True, nullable=False)
    from_branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    to_branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False)
    from_batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=True)
    batch_number = Column(String(80), default="")
    expiry_date = Column(Date, nullable=True)
    quantity = Column(Integer, nullable=False)
    # what `quantity` counts: a whole box or a single tablet. A lot left as loose tablets can travel too, and "25"
    # alone would not say which it was. Every transfer written before this column existed counted boxes.
    unit = Column(String(10), default="box", server_default="box", nullable=False)
    status = Column(String(30), default="completed")
    notes = Column(String(255), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now)
    # in-transit transfers (ship, then the destination confirms receipt): who closed it and when
    closed_by = Column(Integer, nullable=True)
    closed_at = Column(DateTime, nullable=True)

    from_branch = relationship("Branch", foreign_keys=[from_branch_id])
    to_branch = relationship("Branch", foreign_keys=[to_branch_id])
    medicine = relationship("Medicine")
    creator = relationship("User", foreign_keys=[created_by])
    lines = relationship("StockTransferLine", back_populates="transfer", cascade="all, delete-orphan")


class StockTransferLine(Base):
    """One source batch shipped on an in-transit transfer: kept so the destination can recreate the batch and a cancelled
    transfer can put the units back."""
    __tablename__ = "stock_transfer_lines"

    id = Column(Integer, primary_key=True, index=True)
    transfer_id = Column(Integer, ForeignKey("stock_transfers.id", ondelete="CASCADE"), nullable=False, index=True)
    from_batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=False)
    supplier_id = Column(Integer, nullable=True)
    batch_number = Column(String(80), default="")
    manufacture_date = Column(Date, nullable=True)
    expiry_date = Column(Date, nullable=True)
    quantity = Column(Integer, nullable=False)
    purchase_price = Column(Price, nullable=True)
    selling_price = Column(Price, nullable=True)

    transfer = relationship("StockTransfer", back_populates="lines")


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


class StocktakeSession(Base):
    """One applied stock count: who counted, where, when, and the total difference. Its lines keep what the system
    said and what was counted, so the variance report does not depend on later stock changes."""
    __tablename__ = "stocktake_sessions"

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    note = Column(String(255), default="")
    lines_counted = Column(Integer, nullable=False, default=0)
    lines_with_variance = Column(Integer, nullable=False, default=0)
    variance_units = Column(Integer, nullable=False, default=0)   # net units (counted minus system)
    variance_value = Column(Money, default=0.0)                    # net value at cost
    created_at = Column(DateTime, default=local_now, index=True)

    branch = relationship("Branch")
    user = relationship("User")
    lines = relationship("StocktakeLine", back_populates="session", cascade="all, delete-orphan")


class StocktakeLine(Base):
    __tablename__ = "stocktake_lines"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("stocktake_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    batch_id = Column(Integer, ForeignKey("medicine_batches.id"), nullable=False, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    system_quantity = Column(Integer, nullable=False)
    counted_quantity = Column(Integer, nullable=False)
    variance = Column(Integer, nullable=False)
    # the opened box's tablets, counted and compared on their own so a loose-tablet variance is not reported as zero
    system_loose_units = Column(Integer, nullable=False, default=0, server_default="0")
    counted_loose_units = Column(Integer, nullable=False, default=0, server_default="0")
    variance_loose_units = Column(Integer, nullable=False, default=0, server_default="0")
    unit_cost = Column(Price, default=0.0)
    reason = Column(String(255), default="")

    session = relationship("StocktakeSession", back_populates="lines")
    batch = relationship("MedicineBatch")
    medicine = relationship("Medicine")


class ControlledDispensing(Base):
    """Who a controlled medicine was dispensed to and on which prescription (the register's sale entries)."""
    __tablename__ = "controlled_dispensing"
    __table_args__ = (UniqueConstraint("sale_id", "medicine_id", name="uq_controlled_dispensing_sale_medicine"),)

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=False, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=False, index=True)
    prescription_no = Column(String(60), nullable=False)
    patient_name = Column(String(140), nullable=False)
    patient_national_id = Column(String(20), nullable=False)
    prescriber_name = Column(String(140), nullable=False)
    prescriber_license = Column(String(60), default="")
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=local_now, index=True)
