"""Per-medicine totals for the analytics reports: what sold, in the smallest sellable unit, net of refunds.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from decimal import Decimal
from app.models import Medicine, Sale, SaleItem
from app.modules.analytics.reports_refunds import _discount_share_by_line, _refund_adjustments
from app.modules.analytics.reports_schemas import _Scope
from app.shared.pack_cost import tablets_per_box
from app.shared.services import D, money_float


def smallest_units(tpb_by_med: dict, medicine_id, box_qty, loose_qty) -> tuple[int, str]:
    """Units are counted in the smallest sellable unit: a tablet when the medicine can be split, otherwise a box.
    Loose sales (strip/tablet) are stored in tablets, box sales in boxes, so boxes are converted with tablets per box."""
    tpb = tpb_by_med.get(medicine_id, 1)
    if tpb > 1:
        return int(box_qty or 0) * tpb + int(loose_qty or 0), "tablet"
    return int(box_qty or 0) + int(loose_qty or 0), "box"


def _discounted_lines(db: Session, scope: _Scope) -> list:
    """The lines of the invoices discounted as a whole in the window. Only those need their invoice discount
    spread over them, so the report reads the sale lines of a few invoices instead of every line sold."""
    q = (
        db.query(SaleItem.sale_id, SaleItem.id, SaleItem.medicine_id, SaleItem.line_total, Sale.discount_amount)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.discount_amount != 0)
    )
    return scope.apply_sold(q).order_by(SaleItem.sale_id, SaleItem.id).all()


def _medicine_totals(db: Session, scope: _Scope) -> dict:
    """medicine_id -> {name_en, name_ar, box_qty, loose_qty, revenue, profit}: sold in the window minus refunds
    made in the window, both net of the invoice-level discount the sale carried. The sold part is one grouped
    query; the invoice discounts and the refunds are few and handled in Python."""
    q = scope.apply_sold(
        db.query(
            SaleItem.medicine_id,
            SaleItem.medicine_name_en,
            SaleItem.medicine_name_ar,
            func.sum(case((func.coalesce(SaleItem.unit, "box") == "box", SaleItem.quantity), else_=0)).label("box_qty"),
            func.sum(case((func.coalesce(SaleItem.unit, "box") == "box", 0), else_=SaleItem.quantity)).label("loose_qty"),
            func.sum(SaleItem.line_total).label("revenue"),
            func.sum(SaleItem.line_total - SaleItem.unit_cost * SaleItem.quantity).label("profit"),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
    )
    out: dict = {}
    for r in q.group_by(SaleItem.medicine_id, SaleItem.medicine_name_en, SaleItem.medicine_name_ar).all():
        t = out.setdefault(r.medicine_id, {"name_en": r.medicine_name_en, "name_ar": r.medicine_name_ar,
                                           "box_qty": 0, "loose_qty": 0, "revenue": Decimal("0"), "profit": Decimal("0")})
        t["box_qty"] += int(r.box_qty or 0)
        t["loose_qty"] += int(r.loose_qty or 0)
        t["revenue"] += D(r.revenue or 0)
        t["profit"] += D(r.profit or 0)
    # A discount on the whole invoice is not on the lines, so it comes off them here: each line's share in
    # proportion to its value, the last line taking the rounding rest, exactly as the ETA receipt and a refund
    # split it. Without this the report counts money the shop never charged and disagrees with the summary.
    discounted = _discounted_lines(db, scope)
    shares = _discount_share_by_line([(sale_id, item_id, line, discount)
                                      for sale_id, item_id, _mid, line, discount in discounted])
    for _sale_id, item_id, mid, _line, _discount in discounted:
        t = out.get(mid)  # a discounted line always belongs to a medicine the grouped query returned
        if t is not None:
            t["revenue"] -= shares[item_id]
            t["profit"] -= shares[item_id]
    for a in _refund_adjustments(db, scope):
        t = out.setdefault(a["medicine_id"], {"name_en": a["name_en"], "name_ar": a["name_ar"],
                                              "box_qty": 0, "loose_qty": 0, "revenue": Decimal("0"), "profit": Decimal("0")})
        t["box_qty" if a["unit"] == "box" else "loose_qty"] -= a["qty"]
        t["revenue"] -= a["revenue"]
        t["profit"] -= a["revenue"] - a["cost"]
    return out


def _tablets_per_box(db: Session, medicine_ids=None) -> dict:
    """Tablets in a box per medicine. With medicine_ids only those rows are read (a pharmacy with 100k medicines
    sells a few thousand in a period); a medicine not in the result counts as 1 in smallest_units."""
    q = db.query(Medicine.id, Medicine.strips_per_box, Medicine.tablets_per_strip)
    if medicine_ids is None:
        rows = q.all()
    else:
        ids = [i for i in medicine_ids if i is not None]
        rows = []
        for i in range(0, len(ids), 500):  # stay under the SQL parameter limit
            rows.extend(q.filter(Medicine.id.in_(ids[i:i + 500])).all())
    return {r.id: tablets_per_box(r) for r in rows}


def medicine_rows(db: Session, scope: _Scope, totals_by_med: dict = None) -> list[dict]:
    """Revenue, profit and units sold per medicine, net of refunds on the refund day.

    `totals_by_med` lets a caller that already ran `_medicine_totals` reuse them: the all-time query behind them
    scans every sale line, and the analytics page used to run it twice."""
    if totals_by_med is None:
        totals_by_med = _medicine_totals(db, scope)
    tpb_by_med = _tablets_per_box(db, list(totals_by_med))
    rows = []
    for mid, t in totals_by_med.items():
        units, unit_label = smallest_units(tpb_by_med, mid, t["box_qty"], t["loose_qty"])
        rows.append({
            "medicine_id": mid,
            "name_en": t["name_en"],
            "name_ar": t["name_ar"],
            "units_sold": units,
            "unit": unit_label,
            "revenue": money_float(t["revenue"]),
            "profit": money_float(t["profit"]),
        })
    return rows


def medicine_leaders(db: Session, scope: _Scope, n: int = 8, totals_by_med: dict = None) -> tuple[list, list, list]:
    """Most sold, least sold and highest profit medicines (n each): the same rows as medicine_rows."""
    rows = medicine_rows(db, scope, totals_by_med)
    most = sorted(rows, key=lambda r: r["units_sold"], reverse=True)[:n]
    least = sorted(rows, key=lambda r: r["units_sold"])[:n]
    highest = sorted(rows, key=lambda r: round(r["profit"], 2), reverse=True)[:n]
    return most, least, highest
