"""Suppliers: master data, statements, payments against balances and purchase orders, returns to supplier."""

import logging
from typing import Optional
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, joinedload
from decimal import Decimal
from app.modules.pos.shift_lifecycle import open_drawer_or_none
from app.shared.search import escape_like, fold_arabic, fold_arabic_column, normalize_query, phone_digits_column, phone_like_patterns
from app.core import clock
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.database import WRITE_LOCK
from app.models import (
    Branch,
    Medicine,
    PartyOpeningBalance,
    MedicineBatch,
    PurchaseOrder,
    PurchaseOrderItem,
    StockMovement,
    Supplier,
    SupplierCreditNote,
    SupplierPayment,
    User,
)
from app.core.permissions import has_role
from app.schemas import SupplierCreate, SupplierPaymentIn, SupplierReturnIn, SupplierUpdate
from app.core.security import log_audit
from app.shared.services import (
    D, build_pdf_report, count_en, get_settings_dict, ledger_row, money_float, money_round, movement_cost,
    next_sequence_number, shop_identity_extra, tablets_per_box, unit_qty,
    money_for_column,
)
from app.modules.purchasing.supplier_credit import unapplied_credit, unapplied_credit_by_supplier
from app.modules.purchasing.purchases_service import po_owed_value as _po_owed_value
from app.core.errors import ApiError
from app.shared.print_format import document_date, document_money
from app.shared.document_identity import SUPPLIER_CREDIT_NOTE, freeze_identity, paper_identity
from app.shared.supplier_returns import tax_share_of_return
from fastapi import Response

logger = logging.getLogger(__name__)


SUPPLIER_EDITABLE = ("name_en", "name_ar", "contact_person", "phone", "email", "address", "tax_id", "payment_terms")


def supplier_etag(s) -> str:
    return make_etag(s, SUPPLIER_EDITABLE)


def row_with_etag(obj, etag: str) -> dict:
    row = {col.name: getattr(obj, col.name) for col in obj.__table__.columns}
    row["etag"] = etag
    return row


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


def _supplier_row(s: Supplier, po_count: int, total_purchased) -> dict:
    """One supplier as the list shows them, with its purchase-order roll-up."""
    return {
        "id": s.id,
        "etag": supplier_etag(s),
        "name_en": s.name_en,
        "name_ar": s.name_ar,
        "contact_person": s.contact_person,
        "phone": s.phone,
        "email": s.email,
        "address": s.address,
        "tax_id": s.tax_id,
        "payment_terms": s.payment_terms,
        "is_active": s.is_active,
        "balance_due": money_float(D(s.balance_due)),
        "po_count": po_count,
        "total_purchased": money_float(D(total_purchased)),
    }


def get_supplier(supplier_id: int, db: Session, current_user: User) -> dict:
    """One supplier by id, in the shape the list returns, or 404."""
    s = db.get(Supplier, supplier_id)
    if not s:
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    po_count, total_purchased = (
        db.query(
            func.count(PurchaseOrder.id),
            func.coalesce(func.sum(case((PurchaseOrder.status != "cancelled", PurchaseOrder.total_amount), else_=0)), 0),
        )
        .filter(PurchaseOrder.supplier_id == s.id)
        .one()
    )
    return _supplier_row(s, int(po_count or 0), total_purchased)


def list_suppliers(include_inactive: bool, db: Session, current_user: User,
                   limit: Optional[int] = None, offset: int = 0, search: Optional[str] = None):
    """One page of suppliers plus how many match in total.

    The list used to return every supplier with a per-supplier PO roll-up, so the response grew with the
    pharmacy and a big one shipped hundreds of kilobytes on every view. Callers now take a page and can
    search by either name or phone; `limit` above MAX_LIMIT is capped rather than rejected so an old client
    asking for "everything" still gets a usable answer.
    """
    q = db.query(Supplier)
    if not (include_inactive and has_role(current_user, "admin", "inventory_manager")):
        q = q.filter(Supplier.is_active == True)
    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        like_ar = f"%{escape_like(fold_arabic(term))}%"  # Arabic spellings compare folded (أ/ا, ة/ه, ى/ي, tashkeel)
        conds = [
            Supplier.name_en.ilike(like, escape="\\"),
            fold_arabic_column(Supplier.name_ar).ilike(like_ar, escape="\\"),
            Supplier.phone.ilike(like, escape="\\"),
        ]
        # The same number typed any other way: without the spaces it was saved with, with +20, without the leading
        # zero, or on an Arabic keyboard. Without this the pharmacist sees "no suppliers" and opens a second supplier
        # on a number that is already on file, which splits the payable ledger.
        phone_patterns = phone_like_patterns(term)
        if phone_patterns:
            digits_col = phone_digits_column(Supplier.phone)
            conds += [digits_col.like(p, escape="\\") for p in phone_patterns]
        q = q.filter(or_(*conds))
    total = q.count()
    page = DEFAULT_LIMIT if limit is None or limit <= 0 else min(limit, MAX_LIMIT)
    suppliers = q.order_by(Supplier.name_en.asc()).offset(max(offset, 0)).limit(page).all()
    # PO count and total purchased come from one grouped query, not two queries per supplier
    ids = [s.id for s in suppliers]
    po_stats = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for sid, cnt, tot in (
            db.query(
                PurchaseOrder.supplier_id,
                func.count(PurchaseOrder.id),
                func.coalesce(func.sum(case((PurchaseOrder.status != "cancelled", PurchaseOrder.total_amount), else_=0)), 0),
            )
            .filter(PurchaseOrder.supplier_id.in_(chunk))
            .group_by(PurchaseOrder.supplier_id)
            .all()
        ):
            po_stats[sid] = (cnt or 0, tot)
    out = [_supplier_row(s, *po_stats.get(s.id, (0, 0))) for s in suppliers]
    return out, total


def payables_summary(db: Session) -> dict:
    """How many suppliers owe money and how much, over the whole book rather than one page of it.

    The suppliers page shows a total payables figure; summing the rows it happened to load made that figure
    shrink as soon as the list was paged. One aggregate query answers both numbers.

    A supplier in credit (a credit note larger than what was still payable) counts here with their net position, what
    we owe less the unapplied part of their notes, and is included in the signed total, because leaving them out made
    this say 0.00 while account 2000 carried 1,000.00 in our favour (#2082). `suppliers_in_credit` and `credit_total`
    state that part in words so a negative total is not read as a mistake."""
    credits = unapplied_credit_by_supplier(db)
    net = []
    for s in db.query(Supplier).filter(Supplier.is_active == True).all():  # noqa: E712
        position = D(s.balance_due) - credits.get(s.id, Decimal("0"))
        if position != Decimal("0"):
            net.append(position)
    total = sum(net, Decimal("0"))
    in_credit = [v for v in net if v < 0]
    return {"suppliers_with_balance": len(net), "total_outstanding": money_float(total),
            "suppliers_in_credit": len(in_credit), "credit_total": money_float(-sum(in_credit, Decimal("0")))}


def _name_pair_taken(db: Session, name_en: str, name_ar: str, exclude_id: Optional[int] = None) -> bool:
    """A supplier with the same English AND Arabic name (trimmed, case-insensitive) already exists.
    Names are compared without case, same rule as the cash-drawer names: 'Al-Nil' and 'AL-NIL' read as
    the same supplier in every picker, and a twin splits the payable ledger across two ids."""
    q = db.query(Supplier.id).filter(
        func.lower(func.trim(Supplier.name_en)) == name_en.strip().lower(),
        func.lower(func.trim(Supplier.name_ar)) == name_ar.strip().lower(),
    )
    if exclude_id is not None:
        q = q.filter(Supplier.id != exclude_id)
    return q.first() is not None


def create_supplier(payload: SupplierCreate, db: Session, current_user: User):
    if _name_pair_taken(db, payload.name_en, payload.name_ar):
        raise ApiError(409, "supplier_name_taken",
                       "A supplier with the same name (English and Arabic) already exists. / مورد بنفس الاسم موجود بالفعل.")
    sup = Supplier(**payload.model_dump())
    db.add(sup)
    db.flush()
    log_audit(db, "SUPPLIER_CREATED", "supplier", str(sup.id), f"Added supplier {sup.name_en}", user=current_user)
    db.commit()
    db.refresh(sup)
    return row_with_etag(sup, supplier_etag(sup))  # same shape as the update response and the list rows


def update_supplier(supplier_id: int, payload: SupplierUpdate, db: Session, current_user: User, if_match: Optional[str]):
    with WRITE_LOCK:
        sup = db.query(Supplier).filter(Supplier.id == supplier_id).with_for_update().first()
        if not sup:
            raise ApiError(404, "supplier_not_found", "Supplier not found.")
        if not if_match_ok(if_match, supplier_etag(sup)):
            raise ApiError(412, "supplier_changed_elsewhere", PRECONDITION_DETAIL)
        changes = payload.model_dump(exclude_unset=True)
        if "name_en" in changes or "name_ar" in changes:
            if _name_pair_taken(db, changes.get("name_en", sup.name_en), changes.get("name_ar", sup.name_ar),
                                exclude_id=sup.id):
                raise ApiError(409, "supplier_name_taken",
                               "A supplier with the same name (English and Arabic) already exists. / مورد بنفس الاسم موجود بالفعل.")
        for k, v in changes.items():
            setattr(sup, k, v)
        if changes:
            log_audit(db, "SUPPLIER_UPDATED", "supplier", str(sup.id), f"Updated {', '.join(sorted(changes))}", user=current_user)
        db.commit()
        db.refresh(sup)
        return row_with_etag(sup, supplier_etag(sup))


def deactivate_supplier(supplier_id: int, db: Session, current_user: User):
    with WRITE_LOCK:
        sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
        if not sup:
            raise ApiError(404, "supplier_not_found", "Supplier not found.")
        if not sup.is_active:
            raise ApiError(400, "supplier_already_inactive", "Supplier is already deactivated.")
        if D(sup.balance_due) > Decimal("0"):
            raise ApiError(400, "supplier_has_balance", f"Settle the outstanding balance ({sup.balance_due:.2f} EGP) before deactivating this supplier.")
        sup.is_active = False
        log_audit(db, "SUPPLIER_DEACTIVATED", "supplier", str(sup.id), f"Deactivated {sup.name_en}", user=current_user, severity="warning")
        db.commit()
        return {"status": "deactivated"}


def reactivate_supplier(supplier_id: int, db: Session, current_user: User):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    if sup.is_active:
        raise ApiError(400, "supplier_already_active", "Supplier is already active.")
    sup.is_active = True
    log_audit(db, "SUPPLIER_REACTIVATED", "supplier", str(sup.id), f"Reactivated {sup.name_en}", user=current_user)
    db.commit()
    return {"status": "active"}


def list_supplier_payments(supplier_id: int, db: Session, current_user: User):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    pays = (
        db.query(SupplierPayment)
        .filter(SupplierPayment.supplier_id == supplier_id)
        .order_by(SupplierPayment.paid_at.desc())
        .all()
    )
    po_numbers = _lookup(db, PurchaseOrder, {p.purchase_order_id for p in pays})
    payers = _lookup(db, User, {p.paid_by for p in pays})
    out = []
    for p in pays:
        po = po_numbers.get(p.purchase_order_id)
        payer = payers.get(p.paid_by)
        out.append(
            {
                "id": p.id,
                "amount": money_float(D(p.amount)),
                "payment_method": p.payment_method,
                "reference_no": p.reference_no,
                "notes": p.notes,
                "paid_at": p.paid_at.isoformat() if p.paid_at else None,
                "paid_by_name": payer.full_name_en if payer else "",
                "purchase_order_id": p.purchase_order_id,
                "po_number": po.po_number if po else None,
            }
        )
    return out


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
        tax_share = tax_share_of_return(db, batch, amount)
        total_back = D(amount) + tax_share
        applied = min(total_back, bal) if bal > Decimal("0") else Decimal("0")
        # 'returned' only when NOTHING sellable is left: an opened box's loose tablets stay with the
        # pharmacy, and marking the batch returned would hide them from FEFO, sales and valuation
        if batch.quantity == 0 and (batch.loose_units or 0) == 0:
            batch.status = "returned"
        seq_val = next_sequence_number(db, "credit_note", start_at=0)
        cn = _credit_note(sup, batch, payload, amount, applied, seq_val, current_user, tax_share)
        db.add(cn)
        db.flush()  # the note needs its id: the identity it is issued under is frozen against it, in this transaction
        freeze_identity(db, SUPPLIER_CREDIT_NOTE, cn.id, get_settings_dict(db), batch.branch)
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
            # the note the return created, by identity and by number: a caller that has to fetch the note to find out
            # what it just made cannot print the document it is holding (#2082)
            "id": cn.id,
            "credit_note_number": cn.credit_number,
            "credit_number": cn.credit_number,
            "amount": money_float(amount),
            "applied_to_balance": money_float(applied),
            # what is left of the note is its goods AND their tax, less what was deducted: 500 of goods with 70 of
            # tax that were both deducted leaves nothing, not -70 (#1878)
            "unapplied_credit": money_float(D(amount) + tax_share - applied),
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
        amount=money_for_column(SupplierCreditNote.amount, amount),
        tax_amount=money_for_column(SupplierCreditNote.tax_amount, tax_amount),
        applied_amount=money_for_column(SupplierCreditNote.applied_amount, applied),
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
    # stays whole as unapplied credit, and printing 0.00 reads as if it had been settled. The sentence says what
    # happens to the money in the words a supplier reads; a state name from the database ("not applied yet") left the
    # supplier with a word they cannot act on (#2109).
    applied_cell = (_cn_text(applied, lang) if applied > 0
                    else ("هيتخصم في كشف الحساب الجاي" if lang == "ar" else "deducted on your next statement"))
    # the tax is its own column: "credit 500, applied 570" with nothing between them reads as 570 of goods, and the
    # supplier cannot see what was given back for VAT (#1878). A note that carries no VAT says so instead of printing
    # 0.00: a zero in a tax column reads as a tax figure the supplier can file, and this one is the absence of tax.
    tax_value = D(getattr(note, "tax_amount", 0) or 0)
    if tax_value > 0:
        tax_cell = _cn_text(tax_value, lang)
    elif getattr(note, "purchase_order_id", None):
        tax_cell = "مفيش ضريبة على أمر الشراء ده" if lang == "ar" else "no VAT on this order"
    else:
        tax_cell = "مفيش ضريبة" if lang == "ar" else "no VAT"
    return [[
        name,
        (getattr(note, "batch", None).batch_number if getattr(note, "batch", None) is not None else "-"),
        qty_cell,
        _cn_text(D(note.amount), lang),
        tax_cell,
        applied_cell,
    ]]


def credit_note_document_headers(lang: str = "en"):
    if lang == "ar":
        return ["الدواء", "التشغيلة", "الكمية", "قيمة الإشعار", "الضريبة", "المخصوم من الرصيد"]
    return ["Medicine", "Batch", "Quantity", "Credit", "VAT", "Applied to balance"]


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
    # the supplier has to see which pharmacy issued the note and its tax registration: without them the paper names
    # the goods and the money but not the company asking to be paid (#2109)
    # The identity is the one frozen with the note (#2462), and a note that predates the row says its identity is the
    # current one instead of pretending otherwise.
    paper_settings, identity_note = paper_identity(db, SUPPLIER_CREDIT_NOTE, note.id, get_settings_dict(db), lang=lang)
    pdf_bytes = build_pdf_report(
        title,
        subtitle,
        credit_note_document_headers(lang),
        credit_note_document_rows(note, lang),
        lang=lang,
        extra=shop_identity_extra(paper_settings, lang, identity_note=identity_note),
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
            "tax_amount": money_float(D(getattr(n, "tax_amount", 0) or 0)),
            "total_amount": money_float(D(n.amount) + D(getattr(n, "tax_amount", 0) or 0)),
            "applied_amount": money_float(D(n.applied_amount)),
            # the note is goods plus tax; what is unapplied is that total less what was deducted (#1878)
            "unapplied_credit": money_float(D(n.amount) + D(getattr(n, "tax_amount", 0) or 0) - D(n.applied_amount)),
            "reason": n.reason,
            "medicine_name_en": med.name_en if med else "",
            "medicine_name_ar": med.name_ar if med else "",
            "created_at": n.created_at.isoformat() if n.created_at else None,
        })
    return out


def balance_gap(db: Session, sup: Supplier) -> Decimal:
    """The part of a supplier's `balance_due` that their own documents do not explain.

    What we received (plus its VAT), what we paid, the opening balance typed on the card and the part of a return's
    credit note we applied all move the balance. What is left over is a figure nothing on file accounts for: a balance
    typed by hand, or documents that were deleted while the balance stayed (issue #1449).

    The supplier statement reports the same remainder as `other_adjustments`, but keeps an applied credit note inside it
    rather than subtracting it; here a note is a document, so it explains the balance it moved.

    A note is branch-scoped like everything else here: it hangs off the batch it took stock from (`batch_id`) and the
    order it came with (`purchase_order_id`), so a branch purge deletes it. That is why the purge guard counts the
    applied part of a purged note as a document it is taking away, and why this function, which counts it as an
    explanation, is the number for a supplier whose documents are all still there."""
    pos = db.query(PurchaseOrder).filter(PurchaseOrder.supplier_id == sup.id).all()
    purchased = sum((_po_owed_value(p) for p in pos if p.status in ("received", "partial")), Decimal("0"))
    paid = sum((D(p.amount) for p in db.query(SupplierPayment).filter(SupplierPayment.supplier_id == sup.id).all()),
               Decimal("0"))
    applied = sum((D(n.applied_amount) for n in db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == sup.id).all()),
                  Decimal("0"))
    opening = db.query(PartyOpeningBalance).filter_by(kind="supplier", party_id=sup.id).first()
    opening_balance = D(opening.amount) if opening else Decimal("0")
    return D(sup.balance_due) - (opening_balance + purchased - paid - applied)


def supplier_statement(supplier_id: int, db: Session, current_user: User):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    pos = (
        db.query(PurchaseOrder)
        .options(joinedload(PurchaseOrder.items))
        .filter(PurchaseOrder.supplier_id == supplier_id)
        # by the date the sheet prints, not by when the row was typed: a backdated order entered yesterday used to
        # print above an order dated later, and the supplier's ledger is kept by document date.
        # The order list screen already reads the same way (`/purchase-orders`: order_date desc, id desc).
        .order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc())
        .all()
    )
    pays = (
        db.query(SupplierPayment)
        .filter(SupplierPayment.supplier_id == supplier_id)
        .order_by(SupplierPayment.paid_at.desc())
        .all()
    )
    # purchased = what was actually received (plus the invoice VAT): the same basis as the balance due, so
    # purchased - paid explains the balance. An order that is still pending or was cancelled bought nothing yet.
    total_purchased = sum((_po_owed_value(p) for p in pos if p.status in ("received", "partial")), Decimal("0"))
    total_paid = sum((D(p.amount) for p in pays), Decimal("0"))
    # The first-day opening balance is part of the supplier's balance but is not a purchase, so without it the statement
    # read "purchased 0.00, paid 0.00, balance due 4,300.00" with nothing explaining the difference. `other_adjustments`
    # carries whatever else moved the balance (a balance typed on the card, a return credited back), so the figures always
    # add up to the balance due and nothing is silently hidden.
    opening = db.query(PartyOpeningBalance).filter_by(kind="supplier", party_id=supplier_id).first()
    balance_due = D(sup.balance_due)
    # A credit note is a document the supplier can point at, so it gets its own line and its own number instead of
    # being netted into one unlabelled bucket: 7,790.00 of "other adjustments" that is 8,200.00 of balance from before
    # the statement starts minus 410.00 of credit note is a sheet a supplier cannot reconcile (#1613).
    credits = (
        db.query(SupplierCreditNote)
        .filter(SupplierCreditNote.supplier_id == supplier_id)
        .order_by(SupplierCreditNote.created_at.asc(), SupplierCreditNote.id.asc())
        .all()
    )
    credit_notes = credits
    credits_applied = sum((D(c.applied_amount or 0) for c in credits), Decimal("0"))
    # The part of a credit note nothing was owed against is money in our favour, and it is the reason the net position
    # can be negative. It is a row on the statement with its own number, so the sheet explains the figure instead of
    # showing a balance due of 0.00 next to a credit_available of 1,000.00 (#2082).
    credits_unapplied = sum((D(c.amount) - D(c.applied_amount or 0) for c in credits), Decimal("0"))
    # An opening row is the only thing called an opening balance. A balance typed on the card with no row behind it
    # stays in the adjustments line, where it already was named (#1066) - this change only stops that line from also
    # swallowing the credit notes.
    opening_balance = D(opening.amount) if opening else Decimal("0")
    other_adjustments = balance_due - (opening_balance + total_purchased - credits_applied - total_paid)
    return {
        "supplier_id": sup.id,
        "name_en": sup.name_en,
        "name_ar": sup.name_ar,
        "payment_terms": sup.payment_terms,
        "is_active": sup.is_active,
        "balance_due": money_float(balance_due),
        # the position the supplier and we actually stand in once the unapplied credit notes are read: this is the
        # figure that ties to account 2000, and it is negative when the supplier owes us money (#2082)
        "net_balance": money_float(balance_due - credits_unapplied),
        "opening_balance": money_float(opening_balance),
        "credits_applied": money_float(credits_applied),
        "credits_unapplied": money_float(credits_unapplied),
        "credit_notes": [
            {"id": c.id, "credit_number": c.credit_number, "amount": money_float(D(c.amount)),
             "applied_amount": money_float(D(c.applied_amount or 0)),
             "unapplied_amount": money_float(D(c.amount) - D(c.applied_amount or 0)),
             "created_at": c.created_at.isoformat() if c.created_at else None}
            for c in credit_notes
        ],
        "other_adjustments": money_float(other_adjustments),
        "credit_available": money_float(unapplied_credit(db, sup.id)),
        "total_purchased": money_float(total_purchased),
        "total_paid": money_float(total_paid),
        "purchase_orders": [
            {
                "id": p.id,
                "po_number": p.po_number,
                "status": p.status,
                "order_date": p.order_date.isoformat() if p.order_date else None,
                "total_amount": money_float(D(p.total_amount)),
                # what the order is actually billed at: the goods plus the tax the receipt books onto the account
                "tax_amount": money_float(D(p.tax_amount or 0)),
                "total_with_tax": money_float(D(p.total_amount) + D(p.tax_amount or 0)),
                "paid_amount": money_float(D(p.paid_amount)),
            }
            for p in pos
        ],
        "payments": [
            {
                "id": p.id,
                "amount": money_float(D(p.amount)),
                "payment_method": p.payment_method,
                "reference_no": p.reference_no,
                "paid_at": p.paid_at.isoformat() if p.paid_at else None,
                "purchase_order_id": p.purchase_order_id,
            }
            for p in pays
        ],
    }


def supplier_price_history(supplier_id: int, medicine_id: Optional[int], db: Session, current_user: User):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    q = (
        db.query(PurchaseOrderItem, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrderItem.purchase_order_id == PurchaseOrder.id)
        .options(joinedload(PurchaseOrderItem.medicine))
        .filter(PurchaseOrder.supplier_id == supplier_id, PurchaseOrder.status != "cancelled")
    )
    if medicine_id:
        q = q.filter(PurchaseOrderItem.medicine_id == medicine_id)
    rows = q.order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc()).limit(300).all()
    return [
        {
            "medicine_id": it.medicine_id,
            "medicine_name_en": it.medicine.name_en if it.medicine else "",
            "medicine_name_ar": it.medicine.name_ar if it.medicine else "",
            "unit_cost": money_float(D(it.unit_cost)),
            "quantity_ordered": it.quantity_ordered,
            "po_number": po.po_number,
            "order_date": po.order_date.isoformat() if po.order_date else None,
        }
        for it, po in rows
    ]


def record_supplier_payment(payload: SupplierPaymentIn, db: Session, current_user: User):
    with WRITE_LOCK:
        sup = db.query(Supplier).filter(Supplier.id == payload.supplier_id).with_for_update().populate_existing().first()
        if not sup:
            raise ApiError(404, "supplier_not_found", "Supplier not found.")
        amt = money_round(D(payload.amount))
        if amt <= Decimal("0"):
            raise ApiError(400, "payment_amount_too_small", "Payment amount must be at least 0.01 EGP.")
        bal = D(sup.balance_due)
        if bal <= Decimal("0"):
            raise ApiError(400, "supplier_no_balance", "This supplier has no outstanding balance to pay.")
        if amt > bal:
            raise ApiError(400, "payment_exceeds_balance", f"Payment exceeds supplier balance due ({sup.balance_due:.2f} EGP).")
        po = None
        if payload.purchase_order_id:
            # populate_existing: the row lock alone does not refresh a cached PO, so a receipt another
            # worker committed while this transaction waited on the lock would be invisible here and the
            # payment would be wrongly rejected (or po.paid_amount overwritten from a stale base below)
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == payload.purchase_order_id).with_for_update().populate_existing().first()
            if not po:
                raise ApiError(404, "purchase_order_not_found", "Purchase order not found.")
            if po.supplier_id != sup.id:
                raise ApiError(400, "po_wrong_supplier", "This purchase order belongs to a different supplier.")
            if po.status not in ("received", "partial"):
                raise ApiError(400, "po_nothing_received", f"Cannot pay against purchase order {po.po_number}: nothing was received on it (status '{po.status}').")
            # same for the item rows: re-read them under their own locks, the PO lock's snapshot does not cover them
            po_items = (
                db.query(PurchaseOrderItem)
                .filter(PurchaseOrderItem.purchase_order_id == po.id)
                .with_for_update()
                .populate_existing()
                .all()
            )
            po_open = _po_owed_value(po, po_items) - D(po.paid_amount)
            if amt > po_open:
                raise ApiError(400, "payment_exceeds_po_balance", f"Payment exceeds what is still owed on {po.po_number} ({float(max(po_open, Decimal('0'))):.2f} EGP). Pay on account without a PO for the rest.")

        pay_branch = payload.branch_id or current_user.branch_id
        if pay_branch is None:
            main_b = db.query(Branch).filter(Branch.is_main == True).first()
            pay_branch = main_b.id if main_b else None
        if pay_branch is not None and not db.query(Branch.id).filter(Branch.id == pay_branch).first():
            raise ApiError(404, "branch_not_found", "Branch not found.")
        pay_drawer = open_drawer_or_none(db, pay_branch, current_user) \
            if payload.payment_method == "cash" and pay_branch is not None else None
        pay = SupplierPayment(
            branch_id=pay_branch,
            shift_id=pay_drawer.id if pay_drawer else None,
            supplier_id=payload.supplier_id,
            purchase_order_id=payload.purchase_order_id,
            amount=money_for_column(SupplierPayment.amount, amt),
            payment_method=payload.payment_method,
            reference_no=payload.reference_no,
            notes=payload.notes,
            paid_by=current_user.id,
        )
        db.add(pay)
        sup.balance_due = money_float(max(Decimal("0"), D(sup.balance_due) - amt))
        if po is not None:
            po.paid_amount = money_float(D(po.paid_amount) + amt)

        log_audit(db, "SUPPLIER_PAYMENT", "supplier", str(sup.id), f"Paid {float(amt):.2f} EGP to {sup.name_en}", user=current_user)
        db.commit()
        return {"status": "paid", "new_balance_due": sup.balance_due}
