"""Purchase orders: creation, receiving into FEFO batches, cancelling, and the payables-aging read model."""

from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Optional
from fastapi import Response
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload
from app.core import clock
from app.core.database import WRITE_LOCK
from app.models import (
    Branch,
    Medicine,
    MedicineBatch,
    Notification,
    PurchaseOrder,
    PurchaseOrderItem,
    StockMovement,
    Supplier,
    User,
)
from app.models.base import local_now
from app.core.permissions import has_role
from app.schemas import PurchaseOrderCreate, ReceivePORequest
from app.core.security import log_audit
from app.shared.services import (
    D,
    build_pdf_report,
    get_settings_dict,
    ledger_row,
    money_float,
    money_for_column,
    money_round,
    next_sequence_number,
    payment_terms_days,
    unit_qty,
    movement_cost,
    seller_block,
)
from app.shared.document_identity import PURCHASE_ORDER, paper_identity
from app.core.access import require_own_branch
from app.core.errors import ApiError
from app.modules.catalog import price_change_guard
from app.modules.purchasing.supplier_credit import give_back_credit, unapplied_credit_by_supplier, use_credit_for_balance
from app.shared.print_format import document_date, document_digits, document_money
from app.modules.platform.notification_write import insert_notification_once


_PO_UNIT_WORD_AR = {"box": "علبة", "strip": "شريط", "tablet": "قرص"}
_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")



def _price_change_entry(med, row, batch_number, old_purchase_price, new_purchase_price, *, updated):
    """One selling-price move the receipt made, told to the screen as the history row the guard actually wrote.

    The receipt used to report only a cost change, so a receipt that moved the selling price and left the cost alone
    answered `price_changes: []` while the shelf price had moved (measured 80.00 -> 320.00 with an empty list): the
    till printed the old price and nothing on the screen disagreed with it.
    """
    return {
        "medicine_id": med.id,
        "medicine_name_en": med.name_en,
        "old_purchase_price": money_float(old_purchase_price),
        "new_purchase_price": money_float(new_purchase_price),
        "current_selling_price": money_float(row.old_value),
        "old_selling_price": money_float(row.old_value),
        "new_selling_price": money_float(row.new_value),
        "suggested_selling_price": money_float(row.new_value),
        "updated_default_selling_price": updated,
        "batch_number": batch_number,
        "price_change_source": getattr(row, "source", None),
    }

def _po_number(value, lang: str) -> str:
    """A count or an amount as it is printed: Arabic-Indic digits and the Arabic separators in an Arabic document,
    Latin digits and the Latin point in an English one."""
    try:
        return document_money(value, lang)
    except (InvalidOperation, ValueError, TypeError):
        return document_digits(str(value), lang)


def _po_qty_cell(quantity, unit, lang: str) -> str:
    unit = (unit or "box").strip().lower()
    if lang == "ar":
        return f"{document_digits(str(int(quantity)), lang)} {_PO_UNIT_WORD_AR.get(unit, unit)}"
    return unit_qty(quantity, unit)


def po_document_totals(po):
    """The three figures the printed order ends with: the goods, the VAT the supplier invoices on them, and the
    total the supplier is paid.

    The page used to end on the goods alone, so an order of 500.00 carrying 70.00 of tax printed "Total 500.00"
    while the receipt booked 570.00 onto the supplier and the statement asked for 570.00 (#2515). The order is the
    paper the supplier packs and bills against, so it has to carry the same total as the receipt and the payable.
    """
    goods = po_order_value(po)
    tax = D(po.tax_amount or 0)
    return {"goods": goods, "tax": tax, "total": goods + tax}


def po_document_rows(po, lang: str = "en"):
    """The printed order's table rows (the PDF and the tests share them).

    The order is handed to a supplier, so the quantity has to say what it counts: a bare "20" on the page cannot
    tell 20 boxes from 20 strips, and the supplier packs against it.
    """
    rows = []
    for it in po.items:
        name = ""
        if it.medicine is not None:
            name = (it.medicine.name_ar or it.medicine.name_en) if lang == "ar" else it.medicine.name_en
        rows.append([
            name,
            _po_qty_cell(it.quantity_ordered, it.unit, lang),
            _po_number(it.unit_cost, lang),
            _po_number(D(it.quantity_ordered) * D(it.unit_cost), lang),
        ])
    totals = po_document_totals(po)
    rows.append(["", "", "الإجمالي قبل الضريبة" if lang == "ar" else "Subtotal", _po_number(totals["goods"], lang)])
    if totals["tax"]:
        rows.append(["", "", "الضريبة" if lang == "ar" else "Tax", _po_number(totals["tax"], lang)])
    rows.append(["", "", "الإجمالي" if lang == "ar" else "Total", _po_number(totals["total"], lang)])
    return rows


def po_document_headers(lang: str = "en"):
    if lang == "ar":
        return ["الدواء", "الكمية", "سعر الوحدة", "إجمالي البند"]
    return ["Medicine", "Quantity", "Unit cost", "Line total"]


def po_document_title(po, lang: str = "en") -> str:
    return f"أمر شراء {po.po_number}" if lang == "ar" else f"Purchase order {po.po_number}"


def po_document_subtitle(po, lang: str = "en") -> str:
    supplier = ""
    if po.supplier is not None:
        supplier = (po.supplier.name_ar or po.supplier.name_en) if lang == "ar" else po.supplier.name_en
    branch = ""
    if getattr(po, "branch", None) is not None:
        branch = (po.branch.name_ar or po.branch.name_en) if lang == "ar" else po.branch.name_en
    # day/month/year in Arabic, ISO only for the machine (document_date), never year-first inside Arabic text
    date = document_date(po.order_date, lang)
    parts = [x for x in (supplier, branch, date) if x]
    return " · ".join(parts)


def download_purchase_order_pdf(po_id: int, lang: str, db: Session, current_user: User):
    """The order as the supplier receives it: each line with its unit, the goods, the tax, and the total billed."""
    po = (
        db.query(PurchaseOrder)
        .options(
            joinedload(PurchaseOrder.supplier),
            joinedload(PurchaseOrder.branch),
            joinedload(PurchaseOrder.items).joinedload(PurchaseOrderItem.medicine),
        )
        .filter(PurchaseOrder.id == po_id)
        .first()
    )
    if not po:
        raise ApiError(404, "purchase_order_not_found", "Purchase order not found.")
    require_own_branch(current_user, po.branch_id)
    # The supplier holding this order has to be able to tell which registered shop sent it (#2594). A purchase order
    # is not a tax document and freezes no identity, so the reader hands back today's settings and the sentence that
    # says they are the ones current at the print date.
    settings = get_settings_dict(db)
    paper_settings, identity_note = paper_identity(db, PURCHASE_ORDER, po.id, settings, po.branch, lang)
    pdf_bytes = build_pdf_report(
        po_document_title(po, lang),
        po_document_subtitle(po, lang),
        po_document_headers(lang),
        po_document_rows(po, lang),
        lang=lang,
        extra=seller_block(paper_settings, identity_note, lang, po.branch),
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{po.po_number}.pdf"'},
    )


BUCKET_KEYS = ("current", "1-30", "31-60", "61-90", "90+")


def po_received_value(po, items=None) -> Decimal:
    """What the pharmacy actually owes for a PO: received quantity x unit cost, never the ordered quantity.
    Callers holding a row lock pass the freshly locked item rows so a relationship cached before the
    lock cannot understate the value (a receipt committed during the lock wait would be invisible)."""
    if items is None:
        items = po.items
    return sum((money_round(D(i.quantity_received) * D(i.unit_cost)) for i in items), Decimal("0"))


def po_order_value(po, items=None) -> Decimal:
    """The order's own net value: ordered quantity x unit cost, the base the invoice's VAT is spread over."""
    if items is None:
        items = po.items
    return sum((money_round(D(i.quantity_ordered or 0) * D(i.unit_cost or 0)) for i in items), Decimal("0"))


def po_tax_share(po, items=None, received=None) -> Decimal:
    """The supplier invoice's VAT that belongs to the goods received so far (issue 242, #1878).

    The tax follows the goods, at the proportion the supplier invoiced: `tax x received value / ordered value`. A
    third of the order by value carries a third of its tax, and the receipts together carry exactly the order's tax
    once it completes. The base is the order's own net value - the one on the invoice - never the quantity and never
    what has arrived: dividing by quantity gives a 100.00 line the same tax as a 900.00 line, and dividing by what
    arrived makes the same box carry a different amount of tax depending on when the rest of the order landed.
    """
    if items is None:
        items = po.items
    got = D(received) if received is not None else po_received_value(po, items)
    return tax_proportion(po.tax_amount, got, po_order_value(po, items))


def tax_proportion(tax_amount, part, whole) -> Decimal:
    """`tax x part / whole`, to the piaster: the one place the order's VAT is split by quantity (#1878).

    A receipt, a return, the payable and the ledger all ask the same question - how much of this order's tax belongs
    to this much of it - so they ask it here. A zero or missing order quantity carries no tax rather than dividing
    by it.
    """
    tax = D(tax_amount) if tax_amount else Decimal("0")
    whole = D(whole)
    if tax <= Decimal("0") or whole <= Decimal("0"):
        return Decimal("0")
    return money_round(tax * D(part) / whole)


def po_owed_value(po, items=None) -> Decimal:
    """What the pharmacy owes on a PO whose goods have been received: the received value PLUS the tax that belongs
    to the goods that arrived (issue 242, #1878: unit costs are net of tax, and the tax follows the goods)."""
    return po_received_value(po, items) + po_tax_share(po, items)


def compute_payables_aging(db: Session) -> list:
    """Per-supplier payable buckets by due date (receipt date + payment terms).
    On-account payments are allocated to the oldest open POs first (FIFO).

    A supplier whose balance is negative is in credit: we owe them nothing and they owe us money, because a credit note
    for returned goods was larger than what was still payable (#2082). Their position here is what we owe less what is
    unapplied on their credit notes, so they appear with that negative balance and the credit sits in `current`,
    because no open order explains it: the buckets still add up to the balance and the aging total still ties to
    account 2000 instead of the supplier disappearing from the report."""
    today = clock.today()
    out = []
    # inactive suppliers stay in: a PO ordered before deactivation can still be received and then owes money
    credits = unapplied_credit_by_supplier(db)
    owing = [sup for sup in db.query(Supplier).all()
             if D(sup.balance_due) - credits.get(sup.id, Decimal("0")) != Decimal("0")]
    # one query for every owing supplier's received/partial POs and one for their first receipts (was 2 queries per supplier)
    pos_by_supplier: dict[int, list] = {}
    if owing:
        for po in (
            db.query(PurchaseOrder)
            .filter(PurchaseOrder.supplier_id.in_([s.id for s in owing]), PurchaseOrder.status.in_(["received", "partial"]))
            .order_by(PurchaseOrder.order_date.asc(), PurchaseOrder.id.asc())
            .all()
        ):
            pos_by_supplier.setdefault(po.supplier_id, []).append(po)
    all_po_ids = [p.id for lst in pos_by_supplier.values() for p in lst]
    # What each order is worth and what arrived, line by line, without hydrating a line object per item: a pharmacy
    # with a few thousand orders carries tens of thousands of lines, which is what made this page crawl. Same
    # per-line rounding as po_received_value and po_order_value, so the tax split here is the one the receipt booked.
    received_value: dict[int, Decimal] = {}
    ordered_value: dict[int, Decimal] = {}
    if all_po_ids:
        for po_id, qty, cost, ordered in (
            db.query(PurchaseOrderItem.purchase_order_id, PurchaseOrderItem.quantity_received,
                     PurchaseOrderItem.unit_cost, PurchaseOrderItem.quantity_ordered)
            .filter(PurchaseOrderItem.purchase_order_id.in_(all_po_ids))
            .all()
        ):
            received_value[po_id] = received_value.get(po_id, Decimal("0")) + money_round(D(qty or 0) * D(cost or 0))
            ordered_value[po_id] = ordered_value.get(po_id, Decimal("0")) + money_round(D(ordered or 0) * D(cost or 0))
    first_receipt_all = {}
    if all_po_ids:
        # a partly received PO has no received_date yet: its payment term runs from the first receipt, not from the order date
        first_receipt_all = {
            po_id: first_at
            for po_id, first_at in db.query(MedicineBatch.purchase_order_id, func.min(MedicineBatch.created_at))
            .filter(MedicineBatch.purchase_order_id.in_(all_po_ids))
            .group_by(MedicineBatch.purchase_order_id)
            .all()
        }
    for sup in owing:
        bal = D(sup.balance_due) - credits.get(sup.id, Decimal("0"))
        days = payment_terms_days(sup.payment_terms)
        pos = pos_by_supplier.get(sup.id, [])
        first_receipt = first_receipt_all
        buckets = {k: Decimal("0") for k in BUCKET_KEYS}
        overdue_pos = []
        max_overdue = 0
        # On-account money settles the oldest open PO first (FIFO), so what is still owed
        # belongs to the newest POs: allocate the remaining balance from newest to oldest.
        owed_by_po = {}
        remaining = bal
        for p in sorted(pos, key=lambda x: (x.order_date or today, x.id), reverse=True):
            # the same rule the balance and the ledger use, read from the aggregate above so the aging still
            # does not hydrate a line object per item
            po_tax = tax_proportion(p.tax_amount, received_value.get(p.id, Decimal("0")), ordered_value.get(p.id, Decimal("0")))
            po_outstanding = max(received_value.get(p.id, Decimal("0")) + po_tax - D(p.paid_amount), Decimal("0"))
            owed = min(po_outstanding, remaining) if remaining > Decimal("0") else Decimal("0")
            owed_by_po[p.id] = owed
            remaining -= owed
        for p in pos:
            owed = owed_by_po[p.id]
            if owed <= Decimal("0"):
                continue
            first_at = first_receipt.get(p.id)
            base = p.received_date or (first_at.date() if first_at else None) or p.order_date or today
            due = base + timedelta(days=days)
            od = (today - due).days
            if od <= 0:
                buckets["current"] += owed
            elif od <= 30:
                buckets["1-30"] += owed
            elif od <= 60:
                buckets["31-60"] += owed
            elif od <= 90:
                buckets["61-90"] += owed
            else:
                buckets["90+"] += owed
            if od > 0:
                max_overdue = max(max_overdue, od)
                overdue_pos.append(
                    {"po_number": p.po_number, "due_date": due.isoformat(), "days_overdue": od, "outstanding": money_float(owed)}
                )
        # balance not allocatable to a received/partial PO (e.g. goods not received yet) is not overdue; a negative
        # balance is a credit with this supplier and sits here too, so the buckets keep adding up to the balance
        buckets["current"] += remaining
        entry = {
            "supplier_id": sup.id,
            "name_en": sup.name_en,
            "name_ar": sup.name_ar,
            "payment_terms": sup.payment_terms,
            "balance_due": money_float(bal),
            "buckets": {k: money_float(v) for k, v in buckets.items()},
            "overdue_total": money_float(bal - buckets["current"]),
            "max_days_overdue": max_overdue,
            "overdue_pos": overdue_pos,
        }
        out.append(entry)
    out.sort(key=lambda e: e["balance_due"], reverse=True)
    return out


def payables_aging(db: Session, current_user: User):
    aging = compute_payables_aging(db)
    overdue_suppliers = [e for e in aging if e["overdue_total"] > 0]
    overdue_total = sum((D(e["overdue_total"]) for e in overdue_suppliers), Decimal("0"))
    if overdue_suppliers:
        # one shared overdue notification (same one the background scan keeps fresh), and only when the owner left the rule on
        from app.modules.platform.alerts import _payables, rule_enabled
        if rule_enabled(get_settings_dict(db), "payables"):
            _payables(db)
            db.commit()
    return {
        "as_of": clock.today().isoformat(),
        "overdue_total": money_float(overdue_total),
        "suppliers": aging,
    }


DEFAULT_PO_PAGE = 200


def po_receipt_lots(db: Session, po_ids: list) -> dict:
    """Every lot a purchase order actually took in, in the order it arrived (#1784).

    The order line keeps one `batch_number` and one `expiry_date`, so a second receipt overwrites the first and the
    order can no longer say which lots came in on it - the question asked in an inspection, a supplier dispute, or a
    recall that starts from an invoice. The receipts themselves are already in the ledger: one `purchase` movement
    per receipt, against the order. This reads them back, whole boxes and the tablets of an opened box apart.
    """
    if not po_ids:
        return {}
    rows = (
        db.query(StockMovement)
        .options(joinedload(StockMovement.batch), joinedload(StockMovement.user))
        .filter(
            StockMovement.reference_type == "PO",
            StockMovement.reference_id.in_(list(po_ids)),
            StockMovement.movement_type == "purchase",
        )
        .order_by(StockMovement.created_at, StockMovement.id)
        .all()
    )
    out: dict = {}
    for mv in rows:
        batch = mv.batch
        upb = max(1, mv.units_per_box or 1)
        boxes, loose = divmod(max(0, mv.quantity_change or 0), upb)
        out.setdefault(mv.reference_id, []).append({
            "medicine_id": mv.medicine_id,
            "batch_number": batch.batch_number if batch is not None else "",
            "expiry_date": batch.expiry_date.isoformat() if batch is not None and batch.expiry_date else None,
            "boxes": boxes,
            "loose_units": loose,
            "units_per_box": upb,
            "quantity_tablets": mv.quantity_change,
            "received_at": mv.created_at.isoformat() if mv.created_at else None,
            "received_by_en": mv.user.full_name_en if mv.user is not None else "",
            "received_by_ar": mv.user.full_name_ar if mv.user is not None else "",
        })
    return out


def list_purchase_orders(
    branch_id: Optional[int],
    db: Session,
    current_user: User,
    response: Optional[Response] = None,
    limit: int = DEFAULT_PO_PAGE,
    offset: int = 0,
    status: str = "",
):
    """Newest first, one page at a time; the full match count goes in the X-Total-Count header.
    `status` is an optional comma list (e.g. "pending,partial")."""
    q = db.query(PurchaseOrder)
    if branch_id:
        q = q.filter(PurchaseOrder.branch_id == branch_id)
    wanted = [x.strip() for x in status.split(",") if x.strip()]
    if wanted:
        q = q.filter(PurchaseOrder.status.in_(wanted))
    if response is not None:
        response.headers["X-Total-Count"] = str(q.order_by(None).count())
    orders = (
        q.options(
            joinedload(PurchaseOrder.supplier),
            joinedload(PurchaseOrder.branch),
            joinedload(PurchaseOrder.items).joinedload(PurchaseOrderItem.medicine),
        )
        .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc())
        .limit(limit)
        .offset(offset)
        .all()
    )
    lots_by_po = po_receipt_lots(db, [po.id for po in orders])
    return [
        {
            "id": po.id,
            "po_number": po.po_number,
            "supplier_id": po.supplier_id,
            "supplier_name_en": po.supplier.name_en if po.supplier else "",
            "supplier_name_ar": po.supplier.name_ar if po.supplier else "",
            "branch_id": po.branch_id,
            "branch_name_en": po.branch.name_en if po.branch else "",
            "branch_name_ar": po.branch.name_ar if po.branch else "",
            "status": po.status,
            "approval_status": po.approval_status or "approved",
            "total_amount": po.total_amount,
            "paid_amount": po.paid_amount,
            "tax_amount": money_float(D(po.tax_amount)) if po.tax_amount is not None else None,
            # the figures the printed order ends with, so a gate can assert the page's total without reading a PDF
            "printed_totals": {k: money_float(v) for k, v in po_document_totals(po).items()},
            "order_date": po.order_date.isoformat() if po.order_date else None,
            "expected_date": po.expected_date.isoformat() if po.expected_date else None,
            "received_date": po.received_date.isoformat() if po.received_date else None,
            "notes": po.notes,
            # every lot this order received, in arrival order: the line keeps only the last one (#1784)
            "receipt_lots": lots_by_po.get(po.id, []),
            "items": [
                {
                    "id": it.id,
                    "medicine_id": it.medicine_id,
                    "medicine_name_en": it.medicine.name_en if it.medicine else "",
                    "medicine_name_ar": it.medicine.name_ar if it.medicine else "",
                    "quantity_ordered": it.quantity_ordered,
                    "unit": it.unit or "box",
                    "quantity_received": it.quantity_received,
                    "quantity_remaining": max(0, it.quantity_ordered - it.quantity_received),
                    "unit_cost": it.unit_cost,
                    "line_total": money_float(D(it.quantity_ordered) * D(it.unit_cost)),
                    "batch_number": it.batch_number,
                    "expiry_date": it.expiry_date.isoformat() if it.expiry_date else None,
                    # the lots that line took in; the order-level list above is the same rows, unsplit
                    "receipt_lots": [lot for lot in lots_by_po.get(po.id, []) if lot["medicine_id"] == it.medicine_id],
                }
                for it in po.items
            ],
        }
        for po in orders
    ]


def _check_po_references(db: Session, payload: PurchaseOrderCreate) -> None:
    """Fail with a clear 404/400 for a missing supplier, branch or medicine instead of a database error."""
    sup = db.query(Supplier).filter(Supplier.id == payload.supplier_id).first()
    if not sup:
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    if not sup.is_active:
        raise ApiError(400, "supplier_inactive", "This supplier is inactive. Reactivate it before ordering from it.")
    if not db.query(Branch.id).filter(Branch.id == payload.branch_id).first():
        raise ApiError(404, "branch_not_found", "Branch not found.")
    wanted = {i.medicine_id for i in payload.items}
    found = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(wanted)).all()}
    for mid in sorted(wanted):
        if mid not in found:
            raise ApiError(404, "medicine_not_found", f"Medicine #{mid} not found.")
        if not found[mid].is_active:
            raise ApiError(400, "medicine_inactive", f"Medicine #{mid} is inactive and cannot be ordered.")


def create_purchase_order(payload: PurchaseOrderCreate, db: Session, current_user: User):
    if not payload.items:
        raise ApiError(400, "po_empty", "Purchase order must contain at least one item.")
    with WRITE_LOCK:
        _check_po_references(db, payload)
        seq_val = next_sequence_number(db, "po", start_at=102)
        po_number = f"PO-{clock.today().year}-{seq_val:04d}"
        # price the order at the same 2-decimal cost that is stored on each line and owed on receipt
        total = money_float(sum((D(i.quantity_ordered) * money_round(D(i.unit_cost)) for i in payload.items), Decimal("0")))
        tax = money_round(D(payload.tax_amount)) if payload.tax_amount is not None else None
        if tax is not None and tax > D(total):
            raise ApiError(400, "po_tax_exceeds_total", "الضريبة لا يمكن أن تكون أكبر من إجمالي أمر الشراء. (Tax cannot exceed the order total.)")
        units = {(i.unit or "box").strip().lower() for i in payload.items}
        if units - {"box"}:
            # receiving adds quantity_received to the batch's box count and the credit note prices boxes: an order
            # written in strips would be received as that many boxes, so it is refused rather than mis-booked
            raise ApiError(400, "po_unit_unsupported",
                           "أوامر الشراء بتتكتب بالعلبة، والاستلام بيسجّل التشغيلة بالعلبة. اطلب الشرايط كعلب. "
                           "(Purchase orders are placed in boxes and receiving books a batch in boxes; order strips as boxes.)")
        needs = approval_needed(db, total, current_user)

        po = PurchaseOrder(
            po_number=po_number,
            supplier_id=payload.supplier_id,
            branch_id=payload.branch_id,
            status="pending",
            approval_status=needs,
            total_amount=total,
            paid_amount=0.0,
            tax_amount=money_for_column(PurchaseOrder.tax_amount, tax) if tax is not None else None,
            order_date=clock.today(),
            expected_date=payload.expected_date or (clock.today() + timedelta(days=3)),
            notes=payload.notes,
            created_by=current_user.id,
            items=[
                PurchaseOrderItem(
                    medicine_id=i.medicine_id,
                    quantity_ordered=i.quantity_ordered,
                    unit="box",
                    # a unit cost is entered to the piaster: rounding it to the column's four decimals would store 1.005
                    # where the line total was computed from 1.01, and receiving would then owe a different number
                    unit_cost=money_round(D(i.unit_cost)),
                )
                for i in payload.items
            ],
        )
        db.add(po)
        db.flush()
        insert_notification_once(db, dict(
            title_en=f"New Purchase Order {po_number}",
            title_ar=f"أمر شراء جديد {po_number}",
            message_en=f"Created purchase order worth {total:,.2f} EGP.",
            message_ar=f"تم إنشاء أمر شراء بقيمة {total:,.2f} ج.م.",
            category="purchase",
            severity="info",
            branch_id=payload.branch_id,
        )
    )
        log_audit(db, "PO_CREATED", "purchase_order", str(po.id), f"{po_number} total {total:.2f} EGP", user=current_user)
        db.commit()
        return {"id": po.id, "po_number": po.po_number, "total_amount": po.total_amount, "approval_status": po.approval_status}


def approval_needed(db: Session, total, current_user: User) -> str:
    """'awaiting_approval' when the owner set po_approval_limit above 0 and this order is over it and the buyer is not an admin."""
    if has_role(current_user, "admin"):
        return "approved"
    try:
        limit = Decimal(str(get_settings_dict(db).get("po_approval_limit", "0") or "0"))
    except Exception:
        return "approved"
    return "awaiting_approval" if limit > 0 and D(total) > limit else "approved"


def approve_purchase_order(po_id: int, db: Session, current_user: User):
    with WRITE_LOCK:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).with_for_update().first()
        if not po:
            raise ApiError(404, "purchase_order_not_found", "Purchase order not found.")
        if po.status == "cancelled":
            raise ApiError(400, "po_already_cancelled", "Purchase order is already cancelled.")
        if po.approval_status != "awaiting_approval":
            raise ApiError(400, "po_not_awaiting_approval", "This purchase order is not waiting for approval.")
        po.approval_status = "approved"
        po.approved_by = current_user.id
        po.approved_at = local_now()
        log_audit(db, "PO_APPROVED", "purchase_order", str(po.id), f"{po.po_number} total {D(po.total_amount):.2f} EGP", user=current_user)
        db.commit()
        return {"id": po.id, "po_number": po.po_number, "approval_status": po.approval_status}


def _merge_into_batch(batch: MedicineBatch, received: int, unit_cost: Decimal) -> MedicineBatch:
    """Pour a second delivery of the same lot into the batch already on the shelf.

    Quantity and the received-so-far count add up, and the batch's purchase price becomes the weighted
    average of what was already held and what just arrived, rounded to the piaster, so the batch is
    valued at what it actually cost. Nothing already posted moves: the caller books a movement for the
    delta with this delivery's own unit cost, so every earlier row keeps the cost it was stamped with.
    The batch keeps the supplier and the order it was opened with, and its selling price.
    """
    held = D(batch.quantity)
    arriving = D(received)
    total = held + arriving
    if total > Decimal("0"):
        batch.purchase_price = money_float(money_round((held * D(batch.purchase_price) + arriving * unit_cost) / total))
    batch.quantity = int(total)
    batch.initial_quantity = int(batch.initial_quantity or 0) + received
    return batch


def receive_purchase_order(po_id: int, payload: ReceivePORequest, db: Session, current_user: User):
    today = clock.today()
    if not payload.items:
        raise ApiError(400, "po_receive_empty", "Nothing to receive: add at least one item.")
    with WRITE_LOCK:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).with_for_update().populate_existing().first()
        if not po:
            raise ApiError(404, "purchase_order_not_found", "Purchase order not found.")
        require_own_branch(current_user, po.branch_id)
        if po.status in ("received", "cancelled"):
            raise ApiError(400, "po_status_invalid", f"Cannot receive purchase order with status '{po.status}'.")
        if po.approval_status == "awaiting_approval":
            raise ApiError(400, "po_awaiting_approval", f"Purchase order {po.po_number} is above the approval limit and must be approved by the owner before goods are received.")
        from app.modules.finance.period_close import assert_expense_day_open  # local: finance.ledger imports this module
        # the guard goes on the day this receipt is booked on - today - not on `po.received_date`. Since #1967 the
        # ledger books every receipt on its own day, so the first receipt of an order has nothing to check yet and a
        # later receipt in an open month must not be refused because the first one fell in a closed month (#2145).
        assert_expense_day_open(db, today, "The accounting month this receipt is dated in is closed. The owner can reopen it to record this receipt.")

        # Re-read the item rows under their own locks AFTER the PO lock is held: a receipt another worker
        # committed while this transaction waited on the PO lock is invisible to the join's snapshot (and to a
        # cached copy in this session), and quantity_received += from that stale base would silently drop it.
        items = (
            db.query(PurchaseOrderItem)
            .filter(PurchaseOrderItem.purchase_order_id == po.id)
            .with_for_update()
            .populate_existing()
            .all()
        )
        may_set_default_price = has_role(current_user, "admin", "pharmacist")  # others cannot change selling prices
        items_map = {it.id: it for it in items}
        received_total_value = Decimal("0")
        # what had arrived before this receipt, so the tax it loads is the difference the new quantity makes
        received_before = sum((D(it.quantity_received or 0) for it in items), Decimal("0"))
        price_changes = []

        for rec in payload.items:
            it = items_map.get(rec.item_id)
            if not it:
                raise ApiError(404, "po_item_not_found", f"PO item #{rec.item_id} not found.")
            remaining = it.quantity_ordered - it.quantity_received
            if rec.quantity_received > remaining:
                raise ApiError(400, "po_receive_exceeds_remaining", f"Cannot receive {rec.quantity_received} units; only {remaining} remaining on order.")
            if rec.expiry_date <= today:
                raise ApiError(400, "batch_expired", "Cannot receive an already-expired medicine batch.")
            if rec.manufacture_date and rec.manufacture_date > today:
                raise ApiError(400, "batch_dates_invalid", "Manufacture date cannot be in the future.")
            if rec.manufacture_date and rec.expiry_date <= rec.manufacture_date:
                raise ApiError(400, "batch_dates_invalid", "Expiry date must be after manufacture date.")
            bn = rec.batch_number.strip()
            if not bn:
                raise ApiError(400, "batch_number_required", "Batch number cannot be empty.")
            from app.modules.inventory.recall_service import is_recalled
            if is_recalled(db, it.medicine_id, bn):
                raise ApiError(400, "batch_recalled", f"Lot {bn} is under an open recall and cannot be received.")
            # The rest of a lot is the same lot: the supplier ships the remainder under the same printed
            # number, so receiving it again pours into the batch already on the shelf instead of refusing
            # it (#1468). A different expiry under the same number is a separate batch, because the
            # unique active-lot index allows it and the packs expire on different days.
            same_lot = (
                db.query(MedicineBatch)
                .filter(
                    MedicineBatch.medicine_id == it.medicine_id,
                    MedicineBatch.branch_id == po.branch_id,
                    func.lower(MedicineBatch.batch_number) == bn.lower(),  # 'zz1' is the lot 'ZZ1'
                    MedicineBatch.status == "active",
                )
                .order_by(MedicineBatch.id)
                .with_for_update()
                .all()
            )
            merging = next((b for b in same_lot if b.expiry_date == rec.expiry_date), None)

            med = db.query(Medicine).filter(Medicine.id == it.medicine_id).first()
            old_purchase_price = D(med.purchase_price) if med else Decimal("0")
            new_purchase_price = D(it.unit_cost)
            old_selling_price = D(med.selling_price) if med else Decimal("0")

            # Preserve per-batch selling price without ever overwriting historical batches!
            batch_sell = (
                money_round(D(rec.batch_selling_price))
                if rec.batch_selling_price is not None
                else (
                    money_round(D(rec.new_default_selling_price))
                    if (rec.update_default_selling_price and rec.new_default_selling_price is not None and may_set_default_price)
                    else old_selling_price
                )
            )

            it.quantity_received += rec.quantity_received
            it.batch_number = bn
            it.manufacture_date = rec.manufacture_date
            it.expiry_date = rec.expiry_date

            if merging is not None:
                batch = _merge_into_batch(merging, rec.quantity_received, new_purchase_price)
            else:
                # A lot that carries the medicine's own price is a copy, not a price move - the scanner that keeps
                # `MedicineBatch(selling_price=...)` honest allows a copied price for exactly that reason. Anything
                # else (a price off the supplier's invoice, or a default price this receipt sets) is a price of its
                # own, and a price of its own enters through the guard below.
                carries_own_price = rec.batch_selling_price is not None or (
                    rec.update_default_selling_price and rec.new_default_selling_price is not None
                    and may_set_default_price)
                lot_fields = dict(
                    medicine_id=it.medicine_id,
                    branch_id=po.branch_id,
                    supplier_id=po.supplier_id,
                    purchase_order_id=po.id,
                    batch_number=bn,
                    manufacture_date=rec.manufacture_date,
                    expiry_date=rec.expiry_date,
                    quantity=rec.quantity_received,
                    initial_quantity=rec.quantity_received,
                    purchase_price=money_for_column(MedicineBatch.purchase_price, new_purchase_price),
                    status="active",
                )
                batch = (MedicineBatch(**lot_fields) if carries_own_price or med is None
                         else MedicineBatch(selling_price=med.selling_price, **lot_fields))
                db.add(batch)
                try:
                    with db.begin_nested():  # savepoint: the rest of this receive is unaffected by the answer below
                        db.flush()
                except IntegrityError:
                    # another worker received the same lot for a different PO at the same moment (the unique
                    # active-lot index fired): give the operator the same duplicate answer as the check above
                    raise ApiError(400, "batch_duplicate", f"Batch '{bn}' already exists for this medicine at this branch. Use the supplier's exact batch number or correct the existing batch.")
                if carries_own_price and med is not None:
                    # The lot's own price is a selling price - under `pricing_policy=batch_price` it is what the till
                    # charges - so it enters through the same guard as the medicine's, with the same limit, the same
                    # refusal and the same history row (#2385: a lot received at 400.00 on a medicine priced 68.00 was
                    # accepted with no limit and no trace, and the sale charged 400.00).
                    # `reference` is the medicine's price: a lot that has no price of its own yet is measured from it,
                    # so "no price yet" cannot mean "no limit" for a lot arriving at a number of its own.
                    price_change_guard.apply_to_batch(
                        db, batch, batch_sell, approved=bool(rec.approve_price_change), source="receive",
                        user=current_user, reference=old_selling_price)
            db.add(
                StockMovement(
                    medicine_id=it.medicine_id,
                    batch_id=batch.id,
                    branch_id=po.branch_id,
                    movement_type="purchase",
                    **ledger_row(batch.medicine, rec.quantity_received),
                    unit_cost=money_for_column(StockMovement.unit_cost, new_purchase_price),
                    reference_type="PO",
                    reference_id=po.id,
                    reason=f"Received {po.po_number} (Batch {batch.batch_number})",
                    user_id=current_user.id,
                )
            )
            received_total_value += money_round(D(rec.quantity_received) * new_purchase_price)

            # The owner asked to update the default selling price: do it even when the cost did not change
            # (below, a cost change handles it together with the suggestion).
            if med and new_purchase_price == old_purchase_price and rec.update_default_selling_price and may_set_default_price and rec.new_default_selling_price is not None:
                # A receipt is a writer of the selling price like any other, so it goes through the one guard: past
                # the shop's limit the receipt is refused unless the owner approved it, and the move is recorded.
                price_row = price_change_guard.apply(db, med, D(rec.new_default_selling_price),
                                                     approved=bool(rec.approve_price_change),
                                                     source="receive", user=current_user)
                if price_row is not None:
                    price_changes.append(_price_change_entry(med, price_row, batch.batch_number, old_purchase_price,
                                                             new_purchase_price, updated=True))

            # Detect purchase price change and preserve audit/decision metadata
            if med and new_purchase_price != old_purchase_price:
                margin_ratio = (old_selling_price / old_purchase_price) if old_purchase_price > Decimal("0") else Decimal("1.25")
                suggested_sell = money_round(new_purchase_price * margin_ratio)
                updated_default = False
                price_row = None
                if rec.update_default_selling_price and may_set_default_price:
                    price_row = price_change_guard.apply(
                        db, med,
                        D(rec.new_default_selling_price) if rec.new_default_selling_price is not None else suggested_sell,
                        approved=bool(rec.approve_price_change), source="receive", user=current_user)
                    updated_default = price_row is not None
                entry = {
                    "medicine_id": med.id,
                    "medicine_name_en": med.name_en,
                    "old_purchase_price": money_float(old_purchase_price),
                    "new_purchase_price": money_float(new_purchase_price),
                    "current_selling_price": money_float(old_selling_price),
                    "suggested_selling_price": money_float(suggested_sell),
                    "updated_default_selling_price": updated_default,
                    "batch_number": batch.batch_number,
                }
                if price_row is not None:
                    # the move the receipt actually made, read off the row that recorded it
                    entry["old_selling_price"] = money_float(price_row.old_value)
                    entry["new_selling_price"] = money_float(price_row.new_value)
                    entry["price_change_source"] = getattr(price_row, "source", None)
                price_changes.append(entry)

        # use the freshly locked item rows, not po.items - a relationship cached before the lock would
        # hide the receipt that landed during the wait and flip the status back to 'received' wrongly
        all_fully_received = all(it.quantity_received >= it.quantity_ordered for it in items)
        po.status = "received" if all_fully_received else "partial"
        # the first receipt day wins: payables aging runs the payment terms from the first delivery (a later partial
        # must not push an older debt out of overdue) and the ledger books "goods received" on it. A partial PO
        # used to keep no receipt date and fell back to its order date.
        first_receipt = po.received_date is None
        if first_receipt:
            po.received_date = today

        credit_used = Decimal("0")
        # populate_existing: the row lock alone does not refresh a cached object - the balance must be
        # the one read under the lock, or a payment/return on another worker is silently overwritten
        sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).with_for_update().populate_existing().first()
        if sup:
            # the supplier is owed the goods PLUS the VAT that belongs to them (issue 242): this receipt loads the
            # tax of what it brought, and the receipts together load exactly the order's tax when it completes
            # values, not quantities: this receipt loads the tax of the goods it brought, measured on the same base
            # the return gives it back on (#1878) - a 100.00 line and a 900.00 line do not carry the same tax
            value_after = po_received_value(po, items)
            tax_due = po_tax_share(po, items, value_after) - po_tax_share(po, items, value_after - received_total_value)
            sup.balance_due = money_float(D(sup.balance_due) + received_total_value + tax_due)
            credit_used = use_credit_for_balance(db, sup)

        log_audit(
            db,
            "PO_RECEIVED",
            "purchase_order",
            str(po.id),
            f"Received {po.po_number} ({po.status}, {float(received_total_value):.2f} EGP)"
            + (f", supplier credit used {float(credit_used):.2f} EGP" if credit_used > 0 else ""),
            user=current_user,
        )
        db.commit()
        return {
            "status": po.status,
            "po_number": po.po_number,
            "received_value": money_float(received_total_value),
            "credit_used": money_float(credit_used),
            "price_changes": price_changes,
        }


def cancel_purchase_order(po_id: int, db: Session, current_user: User):
    with WRITE_LOCK:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).with_for_update().first()
        if not po:
            raise ApiError(404, "purchase_order_not_found", "Purchase order not found.")
        require_own_branch(current_user, po.branch_id)
        if po.status == "cancelled":
            raise ApiError(400, "po_already_cancelled", "Purchase order is already cancelled.")
        from app.modules.finance.period_close import assert_expense_day_open  # local: finance.ledger imports this module
        if po.status in ("received", "partial"):
            # its goods-received entry sits on that day in the ledger: cancelling would take it out of a closed month
            assert_expense_day_open(db, po.received_date or po.order_date, "The accounting month this order was received in is closed. The owner can reopen it to cancel this order.")
        if D(po.paid_amount) > Decimal("0"):
            raise ApiError(409, "po_has_payments", f"Cannot cancel PO {po.po_number}: {po.paid_amount:.2f} EGP was already paid to the supplier. Return the goods to the supplier instead so the credit is recorded.")

        # A delivery of this order was poured into a batch another order opened: the two are one pile of
        # stock now, so reversing this order would take the other order's units with it (#1468).
        merged_elsewhere = (
            db.query(StockMovement.id)
            .join(MedicineBatch, MedicineBatch.id == StockMovement.batch_id)
            .filter(
                StockMovement.movement_type == "purchase",
                StockMovement.reference_type == "PO",
                StockMovement.reference_id == po.id,
                MedicineBatch.purchase_order_id != po.id,
            )
            .first()
        )
        if merged_elsewhere:
            raise ApiError(400, "po_stock_moved", f"Cannot cancel PO {po.po_number}: its delivery was poured into a batch another order opened, so the two cannot be separated.")
        linked_batches = db.query(MedicineBatch).filter(MedicineBatch.purchase_order_id == po.id).all()
        for b in linked_batches:
            # a received batch starts with loose_units 0, so loose tablets mean stock moved (a customer
            # tablet return can restore loose units to an otherwise unopened batch) - the reversal below
            # zeroes loose_units, so cancelling here would silently destroy them
            if b.quantity < b.initial_quantity or (b.loose_units or 0) > 0:
                raise ApiError(400, "po_stock_moved", f"Cannot cancel PO {po.po_number}: batch {b.batch_number} already has sold/moved stock.")
            # The rest of this lot was poured into this batch by another delivery, so its units are no longer
            # separable: reversing this order would take the other delivery's stock with it (#1468).
            other_delivery = (
                db.query(StockMovement.id)
                .filter(
                    StockMovement.batch_id == b.id,
                    StockMovement.movement_type == "purchase",
                    StockMovement.reference_type == "PO",
                    StockMovement.reference_id != po.id,
                )
                .first()
            )
            if other_delivery:
                raise ApiError(400, "po_stock_moved", f"Cannot cancel PO {po.po_number}: batch {b.batch_number} also holds stock from another delivery.")
        reversed_val = Decimal("0")
        for b in linked_batches:
            reversed_val += money_round(D(b.quantity) * D(b.purchase_price))
            qty = b.quantity
            # clear exactly the stock read above: without this guard a sale committed on another worker
            # between the check and this write is silently wiped by the absolute zero
            res = db.execute(
                update(MedicineBatch)
                .where(MedicineBatch.id == b.id, MedicineBatch.quantity == qty, MedicineBatch.loose_units == (b.loose_units or 0))
                .values(quantity=0, loose_units=0, status="returned")
            )
            if res.rowcount != 1:
                db.rollback()
                raise ApiError(409, "batch_changed", "Batch stock changed while handling it; refresh and retry.")
            if qty > 0:
                db.add(
                    StockMovement(
                        medicine_id=b.medicine_id,
                        batch_id=b.id,
                        branch_id=b.branch_id,
                        movement_type="return_supplier",
                        **ledger_row(b.medicine, -qty),
                        **movement_cost(b.purchase_price, b.medicine),
                        reference_type="PO_CANCEL",
                        reference_id=po.id,
                        reason=f"Reversed due to cancellation of {po.po_number}",
                        user_id=current_user.id,
                    )
                )
        # the supplier invoice's VAT landed on the payable with the first receipt (receive_purchase_order), so a
        # cancelled order must take it off too, or the pharmacy keeps owing VAT on goods it no longer has
        tax_back = po_tax_share(po)
        if reversed_val > Decimal("0") or tax_back > Decimal("0"):
            sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).with_for_update().populate_existing().first()
            if sup:
                new_bal = D(sup.balance_due) - reversed_val - tax_back
                if new_bal < Decimal("0"):
                    # the part of this order that credit had paid for: give the credit back, do not lose it
                    give_back_credit(db, sup.id, -new_bal)
                    new_bal = Decimal("0")
                sup.balance_due = money_float(new_bal)

        po.status = "cancelled"
        log_audit(db, "PO_CANCELLED", "purchase_order", str(po.id), f"Cancelled {po.po_number}", user=current_user, severity="warning")
        db.commit()
        return {"status": "cancelled", "reversed_value": money_float(reversed_val), "tax_reversed": money_float(tax_back)}
