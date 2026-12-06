"""Refund lines for the analytics reports: what a whole-invoice refund gives back, and what a return takes off.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, StockMovement
from app.modules.analytics.reports_schemas import _Scope
from app.shared.services import D, allocate_money, unit_cost_share


def _refund_window(scope: _Scope) -> tuple[datetime, datetime]:
    """The scope's window, unbounded when either side is open."""
    return scope.start or datetime(1970, 1, 1), scope.end or datetime(2100, 1, 1)


def _discount_share_by_line(rows) -> dict:
    """SaleItem.id -> this line's share of the invoice-level discount on its sale.

    A sale can be discounted as a whole: the till keeps the manual invoice discount and the redeemed loyalty
    points on Sale.discount_amount, and leaves every line's own discount at 0, so SaleItem.line_total is the line
    before that discount. Everything that splits a discounted invoice over its lines - the ETA receipt, and the
    refund a return pays back - does it in proportion to the line values, the last line taking the rounding rest,
    so the shares add up to the invoice exactly. `rows` is (sale_id, item id, line total, sale discount) in item
    order, so the last line of each invoice is the one that takes the rest."""
    by_sale: dict = {}
    for sale_id, item_id, line_total, discount in rows:
        by_sale.setdefault(sale_id, []).append((item_id, D(line_total), D(discount)))
    shares: dict = {}
    for lines in by_sale.values():
        parts = allocate_money(lines[0][2], [value for _item, value, _discount in lines])
        for (item_id, _value, _discount), part in zip(lines, parts):
            shares[item_id] = part
    return shares


def _refunded_invoice_items(db: Session, scope: _Scope, lo: datetime, hi: datetime) -> list[dict]:
    """Whole-invoice refunds whose refund day falls in the window: the invoice's own lines come back off, at cost,
    net of the share of the invoice discount each line carried (what the customer actually got back)."""
    out: list[dict] = []
    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND").group_by(StockMovement.reference_id).subquery()
    )
    day = func.coalesce(first_refund.c.at, Sale.created_at)
    q = (
        db.query(SaleItem.sale_id, SaleItem.id, SaleItem.medicine_id, SaleItem.medicine_name_en,
                 SaleItem.medicine_name_ar, SaleItem.unit, SaleItem.quantity, SaleItem.line_total,
                 SaleItem.unit_cost, Sale.discount_amount)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded", day >= lo, day < hi)
        .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists())
    )
    if scope.branch_id:
        q = q.filter(Sale.branch_id == scope.branch_id)
    rows = q.order_by(SaleItem.sale_id, SaleItem.id).all()
    shares = _discount_share_by_line([(sale_id, item_id, line, discount) for sale_id, item_id, _mid, _en, _ar,
                                      _unit, _qty, line, _cost, discount in rows])
    for sale_id, item_id, mid, en, ar, unit, qty, line, cost, _discount in rows:
        out.append({"medicine_id": mid, "name_en": en, "name_ar": ar, "unit": unit or "box",
                    "qty": int(qty or 0), "revenue": D(line or 0) - shares.get(item_id, Decimal("0")),
                    "cost": D(cost or 0) * D(qty or 0)})
    return out


def _returned_items(db: Session, scope: _Scope, lo: datetime, hi: datetime) -> list[dict]:
    """Returns in the window, each converted to the smallest sellable unit it takes back (see the unit rules below).

    Revenue is what the customer got back minus the tax inside it. A refund hands back what was paid, tax and
    invoice discount included, while every other revenue figure in these reports is tax-exclusive; accounting books
    the return the same way (`_return_effects` takes the returned share of the sale's tax). Reading the refund as
    revenue took the tax of every returned line off revenue a second time, so a taxed return made the medicine
    report, and its xlsx, short by the VAT on the returned units."""
    rq = (
        db.query(SaleReturn.id, SaleReturn.refund_amount, Sale.tax_amount, Sale.total_amount,
                 SaleItem.id, SaleReturnItem.medicine_id, SaleReturnItem.unit, SaleReturnItem.quantity,
                 SaleReturnItem.amount, SaleItem.unit_cost, SaleItem.medicine_name_en, SaleItem.medicine_name_ar,
                 SaleItem.unit)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .outerjoin(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .outerjoin(Sale, Sale.id == SaleReturn.sale_id)
        .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    )
    if scope.branch_id:
        rq = rq.filter(SaleReturn.branch_id == scope.branch_id)
    ret_rows = rq.all()
    ret_ids = sorted({r[5] for r in ret_rows if r[5] is not None})
    meds: dict = {}
    for i in range(0, len(ret_ids), 500):  # only the refunded medicines, not the whole catalog
        meds.update({m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(ret_ids[i:i + 500])).all()})
    line_ids = sorted({r[4] for r in ret_rows if r[4] is not None})
    lines: dict = {}
    for i in range(0, len(line_ids), 500):  # the sale lines that were returned against, for their own pack
        lines.update({l.id: l for l in db.query(SaleItem).filter(SaleItem.id.in_(line_ids[i:i + 500])).all()})
    out: list[dict] = []
    by_return: dict = {}
    for row in ret_rows:
        by_return.setdefault(row[0], []).append(row)
    priced: list = []
    for rows in by_return.values():
        refund = D(rows[0][1] or 0)
        tax = D(rows[0][2] or 0)
        total = D(rows[0][3] or 0)
        # the tax inside this refund at the invoice's own rate, split over the returned lines by what each one gave
        # back: the same net accounting books, and the last line takes the rounding rest so the parts add up exactly
        net_total = refund - (tax * refund / total if total > 0 else Decimal("0"))
        priced.extend(zip(rows, allocate_money(net_total, [D(r[8] or 0) for r in rows])))
    for row, net in priced:
        line_id, mid, unit, qty, amount, unit_cost = row[4], row[5], row[6], row[7], row[8], row[9]
        en, ar, line_unit = row[10], row[11], row[12]
        med = meds.get(mid)
        if unit_cost is None:  # not tied to an invoice line: the medicine's purchase price per box
            per = unit_cost_share(med.purchase_price or 0, "box", med, unit) if med else Decimal("0")
            cost = per * D(qty or 0)
        else:
            # a strip or tablet off a box line costs its share of the box the line was sold under, not the whole
            # box and not today's pack if the catalogue was corrected since
            cost = unit_cost_share(unit_cost, line_unit, med, unit, line=lines.get(line_id)) * D(qty or 0)
        # A sale line is stored in boxes or, when it was sold by strip or tablet, in tablets (the till converts it).
        # A return keeps the unit the customer handed back, so one strip comes back as quantity 1 in strips: counted
        # as one loose unit it would take a single tablet off the units sold instead of the ten in the strip.
        ret_unit = (unit or "box").lower()
        if ret_unit == "box":
            basis_qty, basis_unit = int(qty or 0), "box"
        else:
            if ret_unit == "strip":
                # the strip's own tablets come off the units sold: from the pack the line was sold under when it
                # records one, and from the medicine only for a line written before migration 0066
                line_tps = int(getattr(lines.get(line_id), "tablets_per_strip", 0) or 0)
                per_unit = line_tps if line_tps > 0 else max(1, med.tablets_per_strip or 1) if med is not None else 1
            else:
                per_unit = 1
            basis_qty, basis_unit = int(qty or 0) * per_unit, "tablet"
        out.append({"medicine_id": mid, "name_en": en or (med.name_en if med else ""), "name_ar": ar or (med.name_ar if med else ""),
                    "unit": basis_unit, "qty": basis_qty, "revenue": net, "cost": cost})
    return out


def _refund_adjustments(db: Session, scope: _Scope) -> list[dict]:
    """What refunds take back, per medicine, on the refund day inside the scope window (sales, items and cost).
    Same days as accounting.sale_effects: an invoice refunded in full on its first REFUND movement (or its sale
    day), an invoice with returns per return."""
    lo, hi = _refund_window(scope)
    return _refunded_invoice_items(db, scope, lo, hi) + _returned_items(db, scope, lo, hi)
