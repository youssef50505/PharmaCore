"""Tables for the ETA submission queue (outbox) and the per-POS receipt chain."""
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, Text

from app.core.database import Base
from app.models.base import Money, local_now


class EtaOutbox(Base):
    """One receipt waiting for, or already sent to, ETA. `payload` is the exact JSON text that is hashed and sent."""

    __tablename__ = "eta_outbox"
    __table_args__ = (Index("ix_eta_outbox_status_next", "status", "next_attempt_at"),)

    id = Column(Integer, primary_key=True, index=True)
    branch_id = Column(Integer, ForeignKey("branches.id"), nullable=False, index=True)
    doc_kind = Column(String(10), nullable=False)  # sale | return
    sale_id = Column(Integer, ForeignKey("sales.id"), nullable=True, index=True)
    return_id = Column(Integer, ForeignKey("sale_returns.id"), nullable=True, index=True)
    pos_serial = Column(String(100), nullable=False, default="", index=True)
    receipt_number = Column(String(50), nullable=False, default="")
    uuid = Column(String(64), nullable=True, unique=True)
    previous_uuid = Column(String(64), nullable=False, default="")
    reference_old_uuid = Column(String(64), nullable=False, default="")
    issued_at = Column(DateTime, nullable=True)
    total_amount = Column(Money, default=0.0)
    payload = Column(Text, nullable=False, default="")
    # was this document built from the identity frozen when it was issued (#2593)? False means no frozen row
    # existed and it was built from live settings, which the queue shows rather than let pass as issued under.
    identity_frozen = Column(Boolean, nullable=False, default=True)
    # blocked: cannot be built yet | queued | submitted: accepted by ETA, final check pending
    # valid | invalid: ETA verdict, needs a re-issue | superseded: replaced by a re-issued receipt
    status = Column(String(20), nullable=False, default="queued", index=True)
    attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=False, default="")
    submission_uuid = Column(String(40), nullable=False, default="")
    long_id = Column(String(200), nullable=False, default="")
    created_at = Column(DateTime, default=local_now)
    updated_at = Column(DateTime, default=local_now, onupdate=local_now)


class EtaPosChain(Base):
    """Last receipt UUID issued by each POS. The next receipt's previousUUID is this value."""

    __tablename__ = "eta_pos_chain"

    pos_serial = Column(String(100), primary_key=True)
    last_uuid = Column(String(64), nullable=False, default="")
    updated_at = Column(DateTime, default=local_now, onupdate=local_now)
