"""Returns to supplier: what can come back, the credit note, and its document."""

from decimal import Decimal
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload
from app.core import clock
from app.core.database import WRITE_LOCK
from app.models import (
    Medicine,
    MedicineBatch,
    PurchaseOrder,
    StockMovement,
    Supplier,
    SupplierCreditNote,
    User,
)
from app.schemas import SupplierReturnIn
from app.core.security import log_audit
from app.shared.services import (
    D, build_pdf_report, count_en, money_float, money_round, movement_cost, next_sequence_number,
    tablets_per_box, unit_qty,
)
from app.modules.purchasing.supplier_credit import unapplied_credit
from app.core.errors import ApiError
from app.shared.print_format import document_date, document_money
from fastapi import Response


def _lookup(db: Session, model, ids) -> dict:
    """id -> row for the given ids in chunked IN queries (replaces one query per row)."""
    ids = [i for i in ids if i]
    out = {}
    for i in range(0, len(ids), 500):
        for row in db.query(model).filter(model.id.in_(ids[i:i + 500])).all():
            out[row.id] = row
    return out


DEFAULT_LIMIT = 200
MAX_LIMIT = 1000

def return_to_supplier(supplier_id: int, payload: SupplierReturnIn, db: Session, current_user: User):
    with WRITE_LOCK:
        # row locks (not only the process-local WRITE_LOCK): two workers returning the same lot, or a return racing a
        # receipt/payment on the same supplier, must not both pass the quantity check or lose a balance update
        sup = db.query(Supplier).filter(Supplier.id == supplier_id).with_for_update().populate_existing().first()
        if not sup:
            raise ApiError(404, "supplier_not_found", "Supplier not found.")
        batch = db.query(MedicineBatch).filter(MedicineBatch.id == payload.batch_id).with_for_update().first()
        pack = _check_returnable(sup, batch, payload)
        returned_tablets, amount = _take_from_batch(batch, payload, pack)
        bal = D(sup.balance_due)
        # what the return takes off the payable is the goods AND their tax: the receipt added both
        tax_share = _tax_share_of_return(db, batch, amount)
        total_back = D(amount) + tax_share
        applied = min(total_back, bal) if bal > Decimal("0") else Decimal("0")
        # 'returned' only when NOTHING sellable is left: an opened box's loose tablets stay with the
        # pharmacy, and marking the batch returned would hide them from FEFO, sales and valuation
        if batch.quantity == 0 and (batch.loose_units or 0) == 0:
            batch.status = "returned"
        seq_val = next_sequence_number(db, "credit_note", start_at=0)
        cn = _credit_note(sup, batch, payload, amount, applied, seq_val, current_user, tax_share)
        db.add(cn)
        db.add(_return_movement(sup, batch, payload, returned_tablets, pack, current_user))
        sup.balance_due = money_float(bal - applied)
        log_audit(
            db,
            "SUPPLIER_RETURN",
            "supplier",
            str(sup.id),
            f"{cn.credit_number}: {count_en(payload.quantity, payload.unit, payload.unit + 's')} of batch "
            f"{batch.batch_number}, credit {float(amount):.2f} EGP",
            user=current_user,
            severity="warning",
        )
        db.commit()
        return {
            "credit_number": cn.credit_number,
            "amount": money_float(amount),
            "applied_to_balance": money_float(applied),
            "unapplied_credit": money_float(amount - applied),
            "new_balance_due": sup.balance_due,
            "credit_available": money_float(unapplied_credit(db, sup.id)),
        }


def _check_returnable(sup: Supplier, batch, payload: SupplierReturnIn) -> int:
    """The lot's pack size, after every refusal that stops the return before a row changes."""
    if not batch:
        raise ApiError(404, "batch_not_found", "Batch not found.")
    if batch.supplier_id != sup.id:
        raise ApiError(400, "batch_wrong_supplier", "This batch was not supplied by this supplier.")
    if batch.status not in ("active", "recalled"):  # a recalled lot is exactly what goes back to the supplier
        raise ApiError(400, "batch_not_returnable", f"Batch is {batch.status}; only active or recalled batches can be returned.")
    # A lot can go back as whole boxes or as the loose tablets of an opened box: both are stock the supplier
    # owns, and a lot whose boxes are all opened would otherwise be unreturnable and become a write-off.
    pack = tablets_per_box(batch.medicine) if batch.medicine is not None else 1
    returned_tablets = payload.quantity * pack if payload.unit == "box" else payload.quantity
    in_stock_tablets = batch.quantity * pack + (batch.loose_units or 0)
    if returned_tablets > in_stock_tablets:
        raise ApiError(
            400,
            "batch_quantity_insufficient",
            f"Only {count_en(batch.quantity, 'box', 'boxes')} and "
            f"{count_en(batch.loose_units or 0, 'tablet', 'tablets')} are in stock for this batch.",
        )
    return pack


def _take_from_batch(batch: MedicineBatch, payload: SupplierReturnIn, pack: int):
    """Take the returned tablets out of the lot and price them; returns (tablets, amount).

    One tablet is worth a pack's share of the box it came in, so the credit follows the box price either way.
    """
    returned_tablets = payload.quantity * pack if payload.unit == "box" else payload.quantity
    if payload.unit == "box":
        amount = money_round(D(payload.quantity) * D(batch.purchase_price))
        batch.quantity -= payload.quantity
    else:
        amount = money_round(D(returned_tablets) * D(batch.purchase_price) / D(pack))
        loose = batch.loose_units or 0
        taken_loose = min(loose, returned_tablets)
        batch.loose_units = loose - taken_loose
        rest = returned_tablets - taken_loose
        if rest:  # the lot's whole boxes go next, and the box that is broken leaves its remainder loose
            boxes = -(-rest // pack)
            batch.quantity -= boxes
            batch.loose_units = boxes * pack - rest
    return returned_tablets, amount


def _tax_share_of_return(db: Session, batch: MedicineBatch, amount) -> Decimal:
    """The VAT that comes off when part of an order goes back to the supplier.

    The order carries one tax figure for the whole invoice (`po.tax_amount`), and the receipt books it in full as a
    2100 debit against the payable. A return gives back the same proportion of that tax as of the goods, rounded to
    the piaster the way the rest of the money here is, and never more tax than the order still has uncredited.
    """
    if not batch.purchase_order_id:
        return Decimal("0")
    po = db.query(PurchaseOrder).filter(PurchaseOrder.id == batch.purchase_order_id).first()
    if not po or not po.tax_amount:
        return Decimal("0")
    received_value = sum((D(i.quantity_received or 0) * D(i.unit_cost or 0)) for i in (po.items or []))
    if received_value <= 0:
        return Decimal("0")
    already = sum(
        (D(n.tax_amount or 0) for n in db.query(SupplierCreditNote)
         .filter(SupplierCreditNote.purchase_order_id == po.id).all()),
        Decimal("0"),
    )
    share = (D(po.tax_amount) * D(amount) / received_value).quantize(Decimal("0.01"))
    left = D(po.tax_amount) - already
    return money_round(max(Decimal("0"), min(share, left)))


def _credit_note(sup: Supplier, batch: MedicineBatch, payload: SupplierReturnIn, amount, applied, seq_val: int,
                 current_user: User, tax_amount=Decimal("0")) -> SupplierCreditNote:
    """The credit note this return books against the supplier."""
    return SupplierCreditNote(
        credit_number=f"CN-{clock.today().year}-{seq_val:04d}",
        supplier_id=sup.id,
        batch_id=batch.id,
        purchase_order_id=batch.purchase_order_id,
        medicine_id=batch.medicine_id,
        quantity=payload.quantity,
        unit=payload.unit,
        amount=money_float(amount),
        tax_amount=money_float(tax_amount),
        applied_amount=money_float(applied),
        reason=payload.reason.strip(),
        created_by=current_user.id,
    )


def _return_movement(sup: Supplier, batch: MedicineBatch, payload: SupplierReturnIn, returned_tablets: int, pack: int,
                     current_user: User) -> StockMovement:
    """The ledger row for the tablets that left the lot."""
    return StockMovement(
        medicine_id=batch.medicine_id,
        batch_id=batch.id,
        branch_id=batch.branch_id,
        movement_type="return_supplier",
        # the ledger counts tablets whatever unit went back, so the row is not ledger_row(boxes)
        quantity_change=-returned_tablets,
        units_per_box=pack,
        **movement_cost(batch.purchase_price, batch.medicine),
        reference_type="SUPPLIER_RETURN",
        reference_id=sup.id,
        reason=f"Returned to {sup.name_en}: {payload.reason.strip()}",
        user_id=current_user.id,
    )


_CN_UNIT_WORD_AR = {"box": "علبة", "strip": "شريط", "tablet": "قرص"}
_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def _cn_text(value, lang: str) -> str:
    # money goes through the shared printed-money shape (Arabic-Indic digits and the Arabic separators); a count or a
    # lot number is not money and only gets the digits
    if isinstance(value, Decimal):
        return document_money(value, lang)
    text = str(value)
    return text.translate(_ARABIC_DIGITS) if lang == "ar" else text


def credit_note_document_rows(note, lang: str = "en"):
    """The printed credit note's table rows (the PDF and the tests share them).

    `quantity` counts whatever `unit` says - whole boxes, or the tablets of a lot left as an opened box - and `amount`
    is money; the two are not the same statement. A note can carry 0 boxes with money on it for loose tablets that
    went back, so the amount is printed on its own and never derived from the count, and the count always says what
    it counts: "25 boxes" against 125.00 for 25 tablets is a wrong number on the copy that reaches the supplier.
    """
    name = ""
    med = getattr(note, "medicine", None)
    if med is not None:
        name = (med.name_ar or med.name_en) if lang == "ar" else med.name_en
    quantity = int(note.quantity or 0)
    # the note says what it counted; every note written before the unit column existed counted boxes
    unit = (getattr(note, "unit", None) or "box").strip().lower()
    if lang == "ar":
        qty_cell = f"{_cn_text(quantity, lang)} {_CN_UNIT_WORD_AR.get(unit, _CN_UNIT_WORD_AR['box'])}"
    else:
        qty_cell = unit_qty(quantity, unit)
    applied = D(note.applied_amount or 0)
    # 0 applied is not the same statement as "nothing was deducted": a note against a supplier with no balance due
    # stays whole as unapplied credit, and printing 0.00 reads as if it had been settled
    applied_cell = _cn_text(applied, lang) if applied > 0 else ("لسه ما اتخصمش" if lang == "ar" else "not applied yet")
    return [[
        name,
        (getattr(note, "batch", None).batch_number if getattr(note, "batch", None) is not None else "-"),
        qty_cell,
        _cn_text(D(note.amount), lang),
        applied_cell,
    ]]


def credit_note_document_headers(lang: str = "en"):
    if lang == "ar":
        return ["الدواء", "التشغيلة", "الكمية", "قيمة الإشعار", "المخصوم من الرصيد"]
    return ["Medicine", "Batch", "Quantity", "Credit", "Applied to balance"]


def download_credit_note_pdf(supplier_id: int, credit_id: int, lang: str, db: Session, current_user: User):
    """The note the supplier receives for stock sent back: its boxes, and the money owed for them."""
    note = (
        db.query(SupplierCreditNote)
        .options(joinedload(SupplierCreditNote.supplier))
        .filter(SupplierCreditNote.id == credit_id)
        .first()
    )
    if note is None or note.supplier_id != supplier_id:
        raise ApiError(404, "credit_note_not_found", "Credit note not found.")
    # the note carries medicine_id only; the printed line needs the name in the document's language
    note.medicine = db.get(Medicine, note.medicine_id) if note.medicine_id else None
    note.batch = db.get(MedicineBatch, note.batch_id) if note.batch_id else None
    supplier = note.supplier
    sup_name = ""
    if supplier is not None:
        sup_name = (supplier.name_ar or supplier.name_en) if lang == "ar" else supplier.name_en
    # the printed date reads like the screen: ٠٦/١٢/٢٠٢٦ in Arabic, 2026-12-06 for a machine (document_date)
    created = document_date(note.created_at, lang)
    subtitle = " · ".join([x for x in (sup_name, note.reason or "", created) if x])
    title = (f"إشعار دائن {note.credit_number}" if lang == "ar" else f"Credit note {note.credit_number}")
    pdf_bytes = build_pdf_report(
        title,
        subtitle,
        credit_note_document_headers(lang),
        credit_note_document_rows(note, lang),
        lang=lang,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{note.credit_number}.pdf"'},
    )


def returnable_batches(supplier_id: int, db: Session, current_user: User):
    if not db.query(Supplier.id).filter(Supplier.id == supplier_id).first():
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    batches = (
        db.query(MedicineBatch)
        .options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch))
        # a batch whose boxes are all opened still holds tablets the supplier owns: quantity alone would hide it
        .filter(MedicineBatch.supplier_id == supplier_id, MedicineBatch.status.in_(["active", "recalled"]),
                or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0))
        .order_by(MedicineBatch.expiry_date.asc())
        .all()
    )
    return [
        {
            "batch_id": b.id,
            "batch_number": b.batch_number,
            "medicine_name_en": b.medicine.name_en if b.medicine else "",
            "medicine_name_ar": b.medicine.name_ar if b.medicine else "",
            "branch_name_en": b.branch.name_en if b.branch else "",
            "branch_name_ar": b.branch.name_ar if b.branch else "",
            "quantity": b.quantity,
            "unit": "box",
            "loose_units": b.loose_units or 0,
            "loose_unit": "tablet",
            "available_tablets": b.quantity * (tablets_per_box(b.medicine) if b.medicine is not None else 1)
            + (b.loose_units or 0),
            "expiry_date": b.expiry_date.isoformat(),
            "unit_cost": money_float(D(b.purchase_price)),
        }
        for b in batches
    ]


def list_credit_notes(supplier_id: int, db: Session, current_user: User):
    if not db.query(Supplier.id).filter(Supplier.id == supplier_id).first():
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    notes = (
        db.query(SupplierCreditNote)
        .filter(SupplierCreditNote.supplier_id == supplier_id)
        .order_by(SupplierCreditNote.created_at.desc(), SupplierCreditNote.id.desc())
        .all()
    )
    meds = _lookup(db, Medicine, {n.medicine_id for n in notes})
    out = []
    for n in notes:
        med = meds.get(n.medicine_id)
        out.append({
            "id": n.id,
            "credit_number": n.credit_number,
            "quantity": n.quantity,
            "unit": n.unit or "box",
            "amount": money_float(D(n.amount)),
            "applied_amount": money_float(D(n.applied_amount)),
            "unapplied_credit": money_float(D(n.amount) - D(n.applied_amount)),
            "reason": n.reason,
            "medicine_name_en": med.name_en if med else "",
            "medicine_name_ar": med.name_ar if med else "",
            "created_at": n.created_at.isoformat() if n.created_at else None,
        })
    return out
