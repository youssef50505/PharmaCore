"""Product movement: what sold, what came back and what is sitting on the shelf.

Moved out of report_extras_service.py without a change of behaviour. The service imports these names back,
so anything that imported or patched them there still resolves.
"""
import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from fastapi.responses import Response
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.modules.analytics.report_export import pct_of
from app.modules.analytics.report_extras_core import EXPENSE_AR, EXPENSE_EN, _month_bounds, _owner
from app.core.monthcheck import check_year_month
from app.modules.finance.payroll_paid import (employer_insurance_parts, employer_insurance_total, paid_payroll,
                                                  withheld_parts, withheld_total)
from app.modules.finance import ledger as finance_ledger
from app.modules.finance.accounting import pct_change, sale_effects, totals
from app.core.errors import ApiError
from app.models import (Expense, Medicine, MedicineBatch, PurchaseOrder, Sale, SaleItem, SaleReturnItem, Shift,
                            ShiftHandover, SupplierCreditNote, User)
from app.core.permissions import can_see_profit, effective_roles
from app.shared.services import D, build_excel_report, build_pdf_report, money_float, money_round, tablets_per_box_expr
from app.core import clock
from app.modules.analytics.reports_service import check_branch
from app.modules.analytics.report_export import AR_EXPENSE_CATEGORY, EN_EXPENSE_CATEGORY
from app.shared.print_format import document_datetime, document_digits, document_money, document_month








def _sold_in_window(db: Session, since: datetime, branch_id: Optional[int], show_cost: bool) -> tuple[dict, dict]:
    """Boxes, loose units, revenue and cost sold per medicine since `since`, with each medicine's pack size."""
    cols = [
        SaleItem.medicine_id,
        SaleItem.unit,
        func.sum(SaleItem.quantity),
        func.sum(SaleItem.line_total),
        Medicine.strips_per_box,      # the pack, read in the same statement: a return is converted with it below
        Medicine.tablets_per_strip,
    ]
    if show_cost:
        cols.append(func.coalesce(func.sum(SaleItem.quantity * func.coalesce(SaleItem.unit_cost, 0)), 0))
    iq = (
        db.query(*cols)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(Medicine, Medicine.id == SaleItem.medicine_id)
        .filter(Sale.status == "completed", Sale.created_at >= since)
    )
    if branch_id:
        iq = iq.filter(Sale.branch_id == branch_id)
    sold: dict[int, dict] = {}
    pack: dict[int, int] = {}
    for row in iq.group_by(SaleItem.medicine_id, SaleItem.unit, Medicine.strips_per_box, Medicine.tablets_per_strip).all():
        mid, unit, qty, total = row[0], row[1], row[2], row[3]
        pack[mid] = max(1, int(row[4] or 1) * int(row[5] or 1))
        r = sold.setdefault(mid, {"boxes": 0, "loose": 0, "revenue": Decimal("0"), "cost": Decimal("0")})
        r["boxes" if (unit or "box") == "box" else "loose"] += int(qty or 0)
        r["revenue"] += D(total or 0)
        if show_cost:
            r["cost"] += D(row[6] or 0)

    return sold, pack


def _apply_returns(db: Session, sold: dict, pack: dict, since: datetime, branch_id: Optional[int], show_cost: bool) -> None:
    """Take partial returns off what was sold, in the unit the customer handed back."""
    # a partial return on a still-completed invoice comes off what was sold (a fully returned invoice is already
    # out: its status is "refunded"). Same window as the sale rows, so a return never outruns its own sale.
    # a return is stored in the unit the customer handed back, which can be smaller than the line's unit: five
    # tablets back against a six-box line is a part of one box, not five boxes. Convert with the line's own pack
    # (recorded on the sale line) before subtracting, for the count and for the cost alike.
    rq = (
        db.query(SaleItem.medicine_id, SaleItem.unit, SaleReturnItem.unit, SaleReturnItem.quantity,
                 SaleReturnItem.amount, SaleItem.tablets_per_box, SaleItem.tablets_per_strip, SaleItem.unit_cost)
        .select_from(SaleReturnItem)
        .join(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed", Sale.created_at >= since)
    )
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    for mid, line_unit, ret_unit, qty, amount, line_tpb, line_tps, line_cost in rq.all():
        r = sold.get(mid)
        if r is None:
            continue
        tpb_line = int(line_tpb or 0) or pack.get(mid, 1)  # 0 on a line written before the pack was recorded
        ru = ret_unit or line_unit or "box"
        tablets = int(qty or 0) * (tpb_line if ru == "box" else int(line_tps or 1) if ru == "strip" else 1)
        r["revenue"] -= D(amount or 0)
        if show_cost:
            r["cost"] -= (D(line_cost or 0) * D(tablets) / D(tpb_line)) if (line_unit or "box") == "box" \
                else (D(line_cost or 0) * D(tablets))
        if (line_unit or "box") == "box":
            whole, rest = divmod(tablets, tpb_line)
            r["boxes"] -= whole
            if rest:  # a part of a box came back: the box it was opened from is a box of loose tablets now
                r["boxes"] -= 1
                r["loose"] += tpb_line - rest
        else:
            r["loose"] -= tablets


def _stock_on_hand(db: Session, branch_id: Optional[int]) -> dict:
    """Whole boxes plus loose tablets per medicine, with its cost value."""
    # stock is whole boxes PLUS loose tablets (the serialize_medicine rule): a medicine holding only the
    # loose tablets of opened boxes is still slow-moving stock, and its value includes the loose share
    tpb = tablets_per_box_expr()  # the one pack-size expression, shared with the low-stock rule
    loose_boxes = MedicineBatch.loose_units * 1.0 / tpb
    bq = db.query(MedicineBatch.medicine_id,
                  func.coalesce(func.sum(MedicineBatch.quantity), 0),
                  func.coalesce(func.sum(loose_boxes), 0.0),
                  func.coalesce(func.sum((MedicineBatch.quantity + loose_boxes) * MedicineBatch.purchase_price), 0)).join(
        Medicine, Medicine.id == MedicineBatch.medicine_id).filter(
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0), MedicineBatch.status == "active", MedicineBatch.expiry_date > clock.today())
    if branch_id:
        bq = bq.filter(MedicineBatch.branch_id == branch_id)
    # round the float share before flooring: 7 + 3 loose of 10 can sum one ulp under a whole box
    stock = {mid: (int(D(q or 0) + D(round(float(ls or 0), 6))), D(v or 0))
             for mid, q, ls, v in bq.group_by(MedicineBatch.medicine_id).all()}
    return stock


def _last_sale_dates(db: Session, branch_id: Optional[int], slow_ids: list[int]) -> dict:
    """When each of these medicines last sold, so a slow mover can say how long it has sat."""
    if not slow_ids:
        return {}
    return dict(
        db.query(SaleItem.medicine_id, func.max(Sale.created_at)).join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed", SaleItem.medicine_id.in_(slow_ids),
                *([Sale.branch_id == branch_id] if branch_id else [])).group_by(SaleItem.medicine_id).all()
    )


def _movement_name(m: Medicine) -> dict:
    return {"medicine_id": m.id, "name_en": m.name_en, "name_ar": m.name_ar, "barcode": m.barcode, "category": m.category}


def product_movement(db: Session, days: int, branch_id: Optional[int], limit: int, current_user: User) -> dict:
    """Best sellers in the last N days, and slow movers: stocked products that did not sell in that window."""
    if not effective_roles(current_user) & {"admin", "pharmacist", "inventory_manager"}:
        raise ApiError(403, "report_forbidden", "Permission denied.")
    check_branch(db, branch_id)
    show_cost = can_see_profit(current_user)
    since = datetime.combine(clock.today() - timedelta(days=days - 1), datetime.min.time())

    sold, pack = _sold_in_window(db, since, branch_id, show_cost)
    _apply_returns(db, sold, pack, since, branch_id, show_cost)
    stock = _stock_on_hand(db, branch_id)

    # Active filter without a giant IN list: SQLite refuses more than 32,766 bound values, and a 100k
    # catalogue used to crash this report. Inactive medicines are few, so read those ids instead.
    inactive = {r[0] for r in db.query(Medicine.id).filter(Medicine.is_active == False).all()}  # noqa: E712

    ranked = sorted(((mid, r) for mid, r in sold.items() if mid not in inactive and (r["boxes"] > 0 or r["loose"] > 0)),
                    key=lambda kv: (kv[1]["revenue"], kv[1]["boxes"]), reverse=True)[:limit]
    slow_all = sorted(((mid, qty, value) for mid, (qty, value) in stock.items() if mid not in sold and mid not in inactive),
                      key=lambda x: x[2] if show_cost else Decimal(x[1]), reverse=True)
    slow_pick = slow_all[:limit * 2]

    # Only the rows that are shown are loaded (at most 3 x limit medicines).
    wanted = [mid for mid, _ in ranked] + [mid for mid, _, _ in slow_pick]
    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(wanted)).all()} if wanted else {}

    top = []
    for mid, r in ranked:
        if mid not in meds:
            continue
        row = {**_movement_name(meds[mid]), "boxes_sold": r["boxes"], "loose_units_sold": r["loose"], "revenue": money_float(r["revenue"])}
        if show_cost:
            row["profit"] = money_float(r["revenue"] - r["cost"])
        top.append(row)

    last_sale = _last_sale_dates(db, branch_id, [mid for mid, _, _ in slow_pick])
    slow = []
    for mid, qty, value in slow_pick:
        if mid not in meds:
            continue
        ls = last_sale.get(mid)
        row = {**_movement_name(meds[mid]), "stock_boxes": qty, "last_sale": ls.date().isoformat() if ls else None,
               "days_since_last_sale": (clock.today() - ls.date()).days if ls else None}
        if show_cost:
            row["stock_cost_value"] = money_float(value)
        slow.append(row)
    out = {"days": days, "branch_id": branch_id, "top": top, "slow": slow, "slow_total": len(slow_all)}
    if show_cost:
        out["slow_stock_cost_value"] = money_float(sum((v for _, _, v in slow_all), Decimal("0")))
    return out
