"""EPTTS tables: which serialized pack was sold on which sale line, and the dispense/return event outbox."""
from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, String, Text

from app.core.database import Base
from app.models.base import local_now


class SaleItemSerial(Base):
    """One scanned pack on a sale line. units_sold 0 means the whole pack; a number means that many strips/tablets."""

    __tablename__ = "sale_item_serials"
    __table_args__ = (Index("ix_sale_item_serials_pack", "gtin", "serial"),)

    id = Column(Integer, primary_key=True, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=False, index=True)
    sale_item_id = Column(Integer, ForeignKey("sale_items.id"), nullable=True, index=True)
    medicine_id = Column(Integer, ForeignKey("medicines.id"), nullable=True, index=True)
    gtin = Column(String(14), nullable=False)
    serial = Column(String(20), nullable=False)
    batch = Column(String(20), nullable=False, default="")
    expiry = Column(Date, nullable=True)
    units_sold = Column(Integer, nullable=False, default=0)
    status = Column(String(12), nullable=False, default="sold")  # sold | returned
    created_at = Column(DateTime, default=local_now)


class EpttsEvent(Base):
    """A dispense or return that EDA must learn about. Written in the same transaction as the sale rows."""

    __tablename__ = "eptts_events"
    __table_args__ = (Index("ix_eptts_events_status_created", "status", "created_at"),)

    id = Column(Integer, primary_key=True, index=True)
    event_type = Column(String(12), nullable=False)  # dispense | return
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=True, index=True)
    gtin = Column(String(14), nullable=False)
    serial = Column(String(20), nullable=False)
    batch = Column(String(20), nullable=False, default="")
    units = Column(Integer, nullable=False, default=0)
    occurred_at = Column(DateTime, default=local_now)
    status = Column(String(12), nullable=False, default="pending", index=True)  # pending | exported | synced | failed
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=local_now)
