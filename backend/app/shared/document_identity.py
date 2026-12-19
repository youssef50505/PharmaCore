"""One writer and one reader for the identity a document is issued under (#2245, #2462).

`freeze_identity` writes the row inside the transaction that creates the document; `paper_identity` hands a printer
the settings it should print from and the sentence it carries when nothing was frozen. The two live here together so
there is one list of frozen fields: a second list is how the paper and the e-invoice submission start disagreeing,
which is the defect the row exists to prevent.

The row wins over live settings even where it is empty. A document issued with no phone number has no phone number;
printing today's phone in that gap is the same defect wearing a smaller field. The one row that is not a record is a
row that names no seller at all, which is a sale rung before the shop had configured itself: the paper prints today's
settings for it and carries the sentence that says so, which is what the submission already does (#2593). One sale
must not name one seller on the paper and another to ETA.
"""
from typing import Any, Mapping, Optional

from sqlalchemy.orm import Session

from app.models.document_identity import DocumentIdentity
from app.shared.eta_identity import branch_identity

SALE_RECEIPT = "sale_receipt"
SALE_RETURN = "sale_return"
SUPPLIER_CREDIT_NOTE = "supplier_credit_note"
# Neither of these is ever written by `freeze_identity`: a purchase order is an order, not a tax document, and
# a customer statement is a view of a balance rather than a document issued once (#2594). They read through
# `paper_identity` so the paper prints the settings it was handed and says, in the same sentence as every other
# unfrozen paper, that the identity is the one current at the print date.
PURCHASE_ORDER = "purchase_order"
CUSTOMER_STATEMENT = "customer_statement"

# The sentence a document carries when its identity was never frozen. The owner's words, printed exactly on a PDF:
# a reprint that silently shows today's identity is the defect this table removes, so the paper says which identity
# it is showing.
IDENTITY_NOT_FROZEN_NOTE = "Identity not frozen at issue: printed from current settings."
# The same statement on an Arabic paper. A note only a reader of English understands is half a note, and the Arabic
# counter hands the customer an Arabic slip.
IDENTITY_NOT_FROZEN_NOTE_AR = "هوية المُصدر مش متثبتة وقت الإصدار: مطبوعة من الإعدادات الحالية."

# frozen column -> the key `branch_identity` resolves it under -> the settings key a reader looks for. The
# per-branch shape (`{key}_{branch_id}`) is written as well, because that is the value the resolver reads first.
_BRANCH_FIELDS = (
    ("activity_code", "activity_code", "eta_activity_code"),
    ("pos_serial", "pos_serial", "eta_pos_serial"),
    ("branch_code", "branch_code", "eta_branch_code"),
    ("branch_governorate", "governorate", "eta_branch_governorate"),
    ("branch_region_city", "region_city", "eta_branch_region_city"),
    ("branch_street", "street", "eta_branch_street"),
    ("branch_building", "building_number", "eta_branch_building"),
    ("branch_postal_code", "postal_code", "eta_branch_postal_code"),
)


# A payslip has no row of its own: the payroll month is the document, one per month, so its identity is keyed to the
# month (#2613).
PAYSLIP = "payslip"


def payslip_month_id(month: str) -> int:
    """The id a payroll month's frozen identity is stored under: the month itself, as an integer.

    "2026-11" is written as 202611, so the payslip of a month reads the same identity whether it is printed the week
    the month closes or two years later.
    """
    return int(str(month).replace("-", ""))


def freeze_identity(db: Session, document_type: str, document_id: int, settings: Mapping[str, str],
                    branch: Any = None) -> DocumentIdentity:
    """Write the identity this document is issued under, inside the transaction that creates it.

    Called after the document has an id and before the commit: a document that exists without this row is the state
    the table is meant to make impossible, so the insert is flushed with the document and a failure takes the
    document with it.

    A row already sitting on this (type, id) is overwritten rather than inserted over. The table cannot carry a
    foreign key to four different document tables, so deleting a document (a branch purge does) leaves its row
    behind, and SQLite hands the next document the same id: the row has to describe the document that exists now.
    """
    identity = branch_identity(settings, branch)
    row = (
        db.query(DocumentIdentity)
        .filter(DocumentIdentity.document_type == document_type, DocumentIdentity.document_id == int(document_id))
        .first()
    )
    if row is None:
        row = DocumentIdentity(document_type=document_type, document_id=int(document_id))
        db.add(row)
    row.shop_name_ar = (settings.get("pharmacy_name_ar") or "").strip()
    row.shop_name_en = (settings.get("pharmacy_name_en") or "").strip()
    row.tax_number = (settings.get("tax_number") or "").strip()
    row.phone = (settings.get("phone") or "").strip()
    row.eta_rin = identity["rin"]
    for column, key, _setting_key in _BRANCH_FIELDS:
        setattr(row, column, identity[key])
    db.flush()
    return row


def document_identity(db: Session, document_type: str, document_id: int) -> Optional[DocumentIdentity]:
    """The identity this document was issued under, or None for a document issued before the row was stored."""
    return (
        db.query(DocumentIdentity)
        .filter(DocumentIdentity.document_type == document_type, DocumentIdentity.document_id == int(document_id))
        .first()
    )


def identity_recorded(row: Optional[DocumentIdentity]) -> bool:
    """Does this row name a seller at all?

    A sale rung before the shop configured itself freezes a row with no name, no registration number and no phone;
    the address fields can still be filled, because `branch_identity` falls back to the branch's own address, and an
    address on its own names nobody. Such a row is not a record: the reader falls back to today's settings and says
    so. A row that carries any of the fields that identify the seller wins, its empty fields included - that is what
    keeps a March document printing March's identity.
    """
    if row is None:
        return False
    values = [row.shop_name_ar, row.shop_name_en, row.tax_number, row.phone, row.eta_rin]
    return any((value or "").strip() for value in values)


def identity_settings(settings: Mapping[str, str], row: Optional[DocumentIdentity],
                      branch: Any = None) -> dict[str, str]:
    """Live settings with every field the frozen row holds laid over them, empty fields included.

    The per-branch shape is written too, because `branch_identity` reads `{key}_{branch_id}` before the shared value:
    freezing the shared key alone would leave a two-branch shop printing the other branch's street.
    """
    out = dict(settings)
    if row is None:
        return out
    out["pharmacy_name_ar"] = row.shop_name_ar
    out["pharmacy_name_en"] = row.shop_name_en
    out["tax_number"] = row.tax_number
    out["phone"] = row.phone
    out["eta_rin"] = row.eta_rin
    branch_id = getattr(branch, "id", None)
    for column, _identity_key, setting_key in _BRANCH_FIELDS:
        value = getattr(row, column) or ""
        out[setting_key] = value
        if branch_id is not None:
            out[f"{setting_key}_{branch_id}"] = value
    return out


def shop_block(settings: Mapping[str, str], frozen: bool) -> dict:
    """The four fields a receipt or a voucher prints, and whether they came from a frozen row.

    `frozen` is false on a document written before the identity table existed: that paper prints today's settings,
    and a caller can say so rather than let a reprint pass itself off as the issue.
    """
    return {
        "pharmacy_name_en": settings.get("pharmacy_name_en", "") or "",
        "pharmacy_name_ar": settings.get("pharmacy_name_ar", "") or "",
        "phone": settings.get("phone", "") or "",
        "tax_number": settings.get("tax_number", "") or "",
        "frozen": frozen,
    }


def shop_blocks(db: Session, document_type: str, documents: list, settings: Mapping[str, str]) -> dict:
    """{document id: block} for a page of documents: one query for the frozen rows, settings read once by the caller.

    A history screen asks for a page of documents at a time; a query per row would make the page cost one round trip
    each. The caller reads the settings once and hands them in, so this module keeps no dependency on the services
    layer.
    """
    ids = [doc.id for doc in documents if getattr(doc, "id", None) is not None]
    rows = {}
    if ids:
        rows = {
            row.document_id: row
            for row in db.query(DocumentIdentity).filter(
                DocumentIdentity.document_type == document_type,
                DocumentIdentity.document_id.in_(ids),
            )
        }
    out = {}
    for doc in documents:
        row = rows.get(doc.id)
        recorded = identity_recorded(row)
        out[doc.id] = shop_block(identity_settings(settings, row if recorded else None, getattr(doc, "branch", None)),
                                 recorded)
    return out


def paper_identity(db: Session, document_type: str, document_id: int, settings: Mapping[str, str],
                   branch: Any = None, lang: str = "en") -> tuple[dict[str, str], str]:
    """(the settings this document's paper prints from, the line it carries when nothing was frozen at issue)."""
    row = document_identity(db, document_type, document_id)
    if identity_recorded(row):
        return identity_settings(settings, row, branch), ""
    note = IDENTITY_NOT_FROZEN_NOTE_AR if str(lang).lower() == "ar" else IDENTITY_NOT_FROZEN_NOTE
    return identity_settings(settings, None, branch), note
