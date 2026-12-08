"""The identity a document was issued under, written once when the document is issued (#2245, #2462).

A receipt or a credit note is a paper somebody keeps, and until this table every paper read the shop's identity from
live settings: a sale printed "Tax registration: EG-774-552-901", the setting changed, and the same sale reprinted
"EG-999-888-777" - one invoice, two companies (#2245). A supplier credit note carried no identity of its own at all
and reprinted with whatever the shop called itself that day (#2462).

One row per document, written in the transaction that creates the document and printed from the stored row after.
The column list is the short list of fields these papers print and the e-invoice submits, not a settings snapshot:
every field a reader needs is here, so no reader falls back to live settings for one of them. A half-frozen document
looks right, which is worse than an obviously live one.
"""
from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint

from app.core.database import Base
from app.models.base import local_now


class DocumentIdentity(Base):
    """Who issued this document, as it stood when it was issued."""

    __tablename__ = "document_identities"
    __table_args__ = (UniqueConstraint("document_type", "document_id", name="uq_document_identities_document"),)

    id = Column(Integer, primary_key=True, index=True)
    # sale_receipt | sale_return | supplier_credit_note | payslip: the paper's own type, so each document type has its
    # own id space and a sale 12 and a credit note 12 never share a row
    document_type = Column(String(40), nullable=False)
    document_id = Column(Integer, nullable=False)
    shop_name_ar = Column(String(200), nullable=False, default="")
    shop_name_en = Column(String(200), nullable=False, default="")
    tax_number = Column(String(60), nullable=False, default="")
    phone = Column(String(60), nullable=False, default="")
    # the value the submission sends as seller.rin: eta_rin when it is set, the tax number only as its fallback
    eta_rin = Column(String(60), nullable=False, default="")
    activity_code = Column(String(20), nullable=False, default="")
    pos_serial = Column(String(100), nullable=False, default="")
    branch_code = Column(String(20), nullable=False, default="")
    # the branch address as its parts, because the submission sends them separately and one printed string cannot
    # feed it without being parsed back apart
    branch_governorate = Column(String(100), nullable=False, default="")
    branch_region_city = Column(String(100), nullable=False, default="")
    branch_street = Column(String(200), nullable=False, default="")
    branch_building = Column(String(40), nullable=False, default="")
    branch_postal_code = Column(String(20), nullable=False, default="")
    created_at = Column(DateTime, default=local_now, nullable=False)
