"""Inventory: stock overview and valuation, reorder suggestions, expirations, adjustments and stocktake."""

import math
from datetime import date, timedelta
from typing import List, Optional
from fastapi import Response
from sqlalchemy import and_, case, func, or_, update
from sqlalchemy.orm import Session, joinedload
from decimal import Decimal
from app.core import clock
from app.core.access import require_own_branch
from app.core.database import WRITE_LOCK
from app.models import Branch, Expense, Medicine, MedicineBatch, PurchaseOrder, PurchaseOrderItem, Sale, SaleItem, StockMovement, StocktakeLine, StocktakeSession, Supplier, SupplierCreditNote, User
from app.core.permissions import can_see_cost, can_see_profit
from app.schemas import StockAdjustmentIn, StocktakeItemIn
from app.core.security import in_own_branch, log_audit
from app.shared.search import escape_like, fold_match, normalize_query
from app.shared.services import (
    D, has_batch_rows_expr, is_low_stock, ledger_row, low_stock_expr, money_float, money_round, movement_cost,
    next_sequence_number, sellable_tablets, tablets_per_box, tablets_per_box_expr,
    money_for_column,
)
from app.shared.supplier_returns import tax_share_of_return
from app.core.errors import ApiError
from app.modules.inventory import increase_approval, stocktake_approval
from app.modules.inventory.transit_value import in_transit_stock


def batch_sell_price(b: MedicineBatch):
    """The batch's own selling price, falling back to the medicine's default."""
    return b.selling_price if b.selling_price is not None else (b.medicine.selling_price if b.medicine else 0)


def valuation_summary(db: Session, branch_id: Optional[int], today: date, user: User) -> dict:
    """Stock-on-hand totals, aggregated in SQL: the overview used to load every live batch
    into Python (45k ORM objects, ~1 s at 50k batches) only to sum four numbers.
    A batch's stock is its whole boxes PLUS the loose tablets of an opened one (same rule as
    _expiry_cost and available_tablets): loose tablets are a share of a box, price pro-rata."""
    # A deleted medicine (is_active False) keeps its batches and history, but is not counted as stock on hand.
    conditions = [MedicineBatch.status == "active", MedicineBatch.expiry_date > today, Medicine.is_active == True]  # noqa: E712
    # an opened box leaves loose tablets with quantity 0: they are still stock on hand and still worth money
    conditions.append(or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0))
    if branch_id:
        conditions.append(MedicineBatch.branch_id == branch_id)
    tpb = tablets_per_box_expr()  # the one pack-size expression, shared with the low-stock rule
    loose_boxes = MedicineBatch.loose_units * 1.0 / tpb
    units, loose_share, batches, retail = (
        db.query(
            func.coalesce(func.sum(MedicineBatch.quantity), 0),
            func.coalesce(func.sum(loose_boxes), 0),
            func.count(MedicineBatch.id),
            # the batch's own selling price, else the medicine's default (same rule as batch_sell_price)
            func.coalesce(func.sum((MedicineBatch.quantity + loose_boxes) * func.coalesce(MedicineBatch.selling_price, Medicine.selling_price, 0)), 0),
        )
        .select_from(MedicineBatch)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(*conditions)
        .one()
    )
    # Cost is counted in three states, not one. Expired stock is still on the books - account 1200 carries it at
    # cost and nothing takes it out until a pharmacist writes it off on a day, by hand - so a valuation that summed
    # only the live batches was the screen quietly disagreeing with the ledger, 1,064.00 apart on the demo shop
    # (#2549). Each state is its own figure and the total is their sum, over every batch holding stock whatever its
    # status, so the screen can always be read against 1200 and no filter is left that can drop a batch.
    state = case(
        (and_(MedicineBatch.status == "active", MedicineBatch.expiry_date > today,
              Medicine.is_active == True), "active"),  # noqa: E712
        (or_(MedicineBatch.status == "expired", MedicineBatch.expiry_date <= today), "expired"),
        else_="not_sellable",  # disposed / returned / recalled lots, and a deleted medicine's leftover stock
    )
    holding = [or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0)]
    if branch_id:
        holding.append(MedicineBatch.branch_id == branch_id)
    cost_by_state = {
        state_name: D(amount or 0)
        for state_name, amount in (
            db.query(state, func.coalesce(func.sum((MedicineBatch.quantity + loose_boxes) * MedicineBatch.purchase_price), 0))
            .select_from(MedicineBatch)
            .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
            .filter(*holding)
            .group_by(state)
            .all()
        )
    }
    cost_active = cost_by_state.get("active", Decimal("0"))
    cost_expired = cost_by_state.get("expired", Decimal("0"))
    cost_not_sellable = cost_by_state.get("not_sellable", Decimal("0"))
    valuation = {
        # round before flooring: the per-row float division can sit one ulp under a whole box
        # (7 + 3 loose of 10 sums to 0.9999999999999999) and int() would drop the unit
        # whole boxes plus the fraction of an opened box, so the number is a box equivalent - it says so itself,
        # and the screen labels it from this field rather than from a constant
        "total_active_units": int(D(units or 0) + D(round(float(loose_share or 0), 6))),
        "total_active_units_unit": "box_equivalent",
        "total_batches": int(batches or 0),
        "retail_value": money_float(D(retail or 0)),
    }
    if can_see_profit(user):
        valuation["cost_value"] = money_float(cost_active)
        # its own line, never folded into cost_value and never dropped: the stock a shop cannot sell is still stock
        valuation["expired_cost_value"] = money_float(cost_expired)
        valuation["non_sellable_cost_value"] = money_float(cost_not_sellable)
        # the figure that ties to account 1200: every batch holding stock at cost, in any state
        valuation["cost_value_total"] = money_float(cost_active + cost_expired + cost_not_sellable)
        valuation["potential_profit"] = money_float(D(valuation["retail_value"]) - D(valuation["cost_value"]))
    # Goods on a transfer that has been shipped and not yet received exist in no batch row, so everything above
    # reads low by their value while 1200 still carries it (#2516). They are reported as their own figures, never
    # folded into cost_value: a caller that wants the figure tying to the ledger adds them, and one that wants the
    # shelf alone does not.
    transit = in_transit_stock(db, branch_id)
    valuation["in_transit_transfers"] = transit["transfers"]
    # a box equivalent to three decimals, not floored: a ten-tablet transfer of a thirty-tablet box is a third
    # of a box, and reporting 0 while 13.33 is on the road is the same silence this figure exists to end
    valuation["in_transit_units"] = round(float(transit["units"]), 3)
    valuation["in_transit_units_unit"] = "box_equivalent"
    if can_see_profit(user):
        valuation["in_transit_cost_value"] = money_float(transit["cost_value"])
        valuation["cost_value_with_in_transit"] = money_float(
            D(valuation["cost_value"]) + transit["cost_value"])
        # the four lines the screen prints, added on the server: this is the figure account 1200 carries, and the
        # screen reads it rather than adding money fields itself (#2549)
        valuation["cost_value_total_with_in_transit"] = money_float(
            D(valuation["cost_value_total"]) + transit["cost_value"])
    return valuation


VELOCITY_DAYS = 30  # sales window for the daily average
COVER_DAYS = 30     # an order should cover about this many days of sales


def _daily_sales(db: Session, branch_id: Optional[int], today: date) -> dict:
    """Boxes sold per day for each medicine over the last VELOCITY_DAYS (completed invoices).
    Strips and tablets are stored as tablet lines (quantity in tablets), so they count as that share of a box:
    a pharmacy that sells most of a medicine by the strip no longer looks like it sells nothing."""
    since = clock.now() - timedelta(days=VELOCITY_DAYS)
    q = (
        db.query(SaleItem.medicine_id, SaleItem.unit, func.coalesce(func.sum(SaleItem.quantity), 0),
                 SaleItem.tablets_per_box, Medicine.strips_per_box, Medicine.tablets_per_strip)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .outerjoin(Medicine, Medicine.id == SaleItem.medicine_id)
        .filter(Sale.status == "completed", Sale.created_at >= since, SaleItem.unit.in_(("box", "tablet")))
    )
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    boxes: dict = {}
    for mid, unit, total, line_tpb, spb, tps in q.group_by(
            SaleItem.medicine_id, SaleItem.unit, SaleItem.tablets_per_box,
            Medicine.strips_per_box, Medicine.tablets_per_strip).all():
        # the pack the line was sold under wins (SaleItem.tablets_per_box, recorded by 0066), so correcting the
        # medicine's pack afterwards cannot rescale a past sale; a line from before 0066 has none and falls back to
        # the live pack, the only answer an old row leaves
        per_box_pack = int(line_tpb or 0) or max(1, spb or 1) * max(1, tps or 1)
        per_box = D(total) if unit == "box" else D(total) / D(per_box_pack)
        boxes[mid] = boxes.get(mid, Decimal("0")) + per_box
    return {mid: total / D(VELOCITY_DAYS) for mid, total in boxes.items()}


def _best_fields(q: Optional[dict], qty: int) -> dict:
    """Cheapest supplier quote for a reorder line (empty keys when no supplier has a price for it)."""
    if not q:
        return {"best_supplier_id": None, "best_supplier_name_en": None, "best_supplier_name_ar": None,
                "best_unit_price": None, "best_lead_days": None, "best_min_order_qty": None, "estimated_cost_best": None,
                "best_tablets_per_box": None, "best_unit_price_per_tablet": None}
    qty = max(qty, q["min_order_qty"])  # the supplier will not ship less than its minimum, so price the real order
    return {"best_supplier_id": q["supplier_id"], "best_supplier_name_en": q["supplier_name_en"],
            "best_supplier_name_ar": q["supplier_name_ar"], "best_unit_price": q["unit_price"],
            "best_lead_days": q["lead_days"], "best_min_order_qty": q["min_order_qty"],
            "estimated_cost_best": money_float(D(qty) * D(q["unit_price"])),
            # the pack and the per-tablet basis ride along, so a suggested order can be compared with the pack the
            # shop already stocks instead of only with its box price (#1740)
            "best_tablets_per_box": q.get("tablets_per_box"), "best_unit_price_per_tablet": q.get("unit_price_per_tablet")}


def reorder_suggestions(db: Session, branch_id: Optional[int], today: date) -> list:
    """Active medicines at or under their minimum stock, with a suggested order size and its estimated cost.

    A medicine with no batch rows is left out (the #188 rule, shared with the low-stock bell and the catalogue list):
    it has no sales history, so its suggestion could not be demand-driven, and after a catalogue import the list would
    be the whole catalogue. A first order for a brand-new item is a deliberate purchase, not a suggestion.
    """
    # One pass over the live batches, grouped per medicine, joined to the catalog. The old shape
    # (LEFT JOIN + GROUP BY + HAVING) let SQLite drive the join from the batches side when a branch was
    # selected: 35 s for one branch at 50k batches, versus ~20 ms here.
    # Loose tablets count as their share of a box (same rule as available_tablets): without them a
    # medicine whose stock sits in opened boxes looks understocked and gets ordered while the shelf is full.
    # The comparison stays in whole TABLETS on both sides (no division, no float): the sum is exact and
    # a boundary like 2.5 boxes vs a minimum of 2 boxes (25 > 20 tablets) can never flip.
    avail = sellable_tablets(db, branch_id, today)
    avail_expr = func.coalesce(avail.c.tablets, 0)
    rows = (
        db.query(
            Medicine.id,
            Medicine.name_en,
            Medicine.name_ar,
            Medicine.barcode,
            Medicine.min_stock,
            Medicine.purchase_price,
            Medicine.strips_per_box,
            Medicine.tablets_per_strip,
            avail_expr.label("available_tablets"),
        )
        .outerjoin(avail, avail.c.medicine_id == Medicine.id)
        .filter(Medicine.is_active == True)  # noqa: E712
        .filter(low_stock_expr(avail, has_batch_rows_expr(db, branch_id)))
        .order_by(Medicine.id.asc())
        .all()
    )
    suggestions = []
    daily = _daily_sales(db, branch_id, today)
    from app.modules.purchasing.supplier_prices_service import best_quotes
    quotes = best_quotes(db, [r.id for r in rows], with_medicine=False)  # cheapest supplier quote per medicine, when a price list exists
    # what is already on its way: approved purchase orders not fully received yet (same branch scope as
    # the stock sum). Orders still awaiting approval do not count - they may be rejected, so counting
    # them could suppress a reorder the shelf actually needs.
    on_q = (db.query(PurchaseOrderItem.medicine_id.label("medicine_id"),
                     func.sum(PurchaseOrderItem.quantity_ordered - PurchaseOrderItem.quantity_received).label("on_order"))
            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
            .filter(PurchaseOrder.status.in_(["pending", "partial"]), PurchaseOrder.approval_status == "approved"))
    if branch_id:
        on_q = on_q.filter(PurchaseOrder.branch_id == branch_id)
    on_order = {mid: max(0, int(q or 0)) for mid, q in on_q.group_by(PurchaseOrderItem.medicine_id).all()}
    for r in rows:
        r_tpb = max(1, r.strips_per_box or 1) * max(1, r.tablets_per_strip or 1)
        available = int(r.available_tablets or 0) // r_tpb  # box-equivalents, whole boxes down
        per_day = daily.get(r.id, Decimal("0"))
        # the shelf must last until the order ARRIVES (supplier lead days on the cheapest quote), then
        # through the cover window; the old rules (twice the minimum, at least 10) stay as the floor
        lead = int((quotes.get(r.id) or {}).get("lead_days") or 0)
        by_sales = math.ceil(per_day * (COVER_DAYS + lead)) - available
        incoming = on_order.get(r.id, 0)
        # the raw need minus what an open order already brings; never below zero - a covered medicine
        # stays listed (it is still under its minimum) but suggests ordering nothing more
        suggested_qty = max(0, max(r.min_stock * 2 - available, 10, by_sales) - incoming)
        suggestions.append(
            {
                "medicine_id": r.id,
                "name_en": r.name_en,
                "name_ar": r.name_ar,
                "barcode": r.barcode,
                "available_quantity": available,
                "min_stock": r.min_stock,
                "avg_daily_sales": float(round(per_day, 2)),
                "days_of_cover": round(available / float(per_day), 1) if per_day > 0 else None,
                "on_order_qty": incoming,  # boxes an approved open purchase order already brings
                "suggested_order_qty": suggested_qty,
                "cover_target_days": COVER_DAYS + lead,  # the window the suggestion covers (cover + lead time)
                "estimated_cost": money_float(D(suggested_qty) * D(r.purchase_price)),
                **_best_fields(quotes.get(r.id), suggested_qty),
            }
        )
    return suggestions


def overview_batch_row(b: MedicineBatch, today: date, show_cost: bool = True) -> dict:
    """One batch as the inventory page lists it.

    The row carries the loose tablets of an opened box and the row's own cost value, both from the same helper the
    expirations page uses (_batch_cost -> _expiry_cost): the screen used to multiply `quantity * purchase_price`
    itself, so a batch of 2 boxes plus 5 loose tablets printed 200 in a row while the card above it counted 250, and
    a batch whose boxes were all opened printed 0.00 for stock that is physically on the shelf.

    A role that sells without seeing costs gets no `purchase_price` and no `cost_value` at all - the fields are left
    out rather than sent as 0, which would print as a real (and false) number on any report built from this payload.
    """
    tpb = tablets_per_box(b.medicine) if b.medicine is not None else 1
    row = {
        "id": b.id,
        "medicine_id": b.medicine_id,
        "medicine_name_en": b.medicine.name_en if b.medicine else "",
        "medicine_name_ar": b.medicine.name_ar if b.medicine else "",
        "barcode": b.medicine.barcode if b.medicine else "",
        "branch_id": b.branch_id,
        "branch_name_en": b.branch.name_en if b.branch else "",
        "branch_name_ar": b.branch.name_ar if b.branch else "",
        "supplier_name": b.supplier.name_en if b.supplier else "",
        "batch_number": b.batch_number,
        "manufacture_date": b.manufacture_date.isoformat() if b.manufacture_date else None,
        "expiry_date": b.expiry_date.isoformat(),
        "days_left": (b.expiry_date - today).days,
        "quantity": b.quantity,
        # an opened box holds no whole boxes but still holds tablets: both numbers travel, each with its unit
        "loose_units": b.loose_units or 0,
        "loose_unit": "tablet",
        "units_per_box": tpb,
        "initial_quantity": b.initial_quantity,
        "selling_price": batch_sell_price(b),
        "status": "expired" if (b.expiry_date <= today and b.status == "active") else b.status,
    }
    if show_cost:
        row["purchase_price"] = b.purchase_price
        row["cost_value"] = money_float(_expiry_cost(b.quantity, b.loose_units, tpb, b.purchase_price))
    return row


def movement_row(mv: StockMovement) -> dict:
    return {
        "id": mv.id,
        "medicine_name_en": mv.medicine.name_en if mv.medicine else "",
        "medicine_name_ar": mv.medicine.name_ar if mv.medicine else "",
        "batch_number": mv.batch.batch_number if mv.batch else "",
        "branch_name_en": mv.branch.name_en if mv.branch else "",
        "branch_name_ar": mv.branch.name_ar if mv.branch else "",
        "movement_type": mv.movement_type,
        "quantity_change": mv.quantity_change,  # tablets, the smallest sellable unit
        "unit": "tablet",
        "units_per_box": mv.units_per_box,
        # the cost says what it is per: the box price it was posted at, the tablet cost, and the value of this row
        "unit_cost": mv.unit_cost, "unit_cost_unit": mv.cost_basis or "unknown",
        "unit_cost_per_tablet": _per_tablet(mv), "unit_cost_per_tablet_unit": "tablet",
        "value": _movement_value(mv),
        "reason": mv.reason,
        "user_name": mv.user.full_name_en if mv.user else "System",
        "created_at": mv.created_at.isoformat(),
    }


def _per_tablet(mv) -> Optional[float]:
    """What one tablet of this movement cost: the stored tablet cost, then the box price over the row's own pack, then
    the batch it came from. The same order the valuation prices the row with, so the screen and the total agree on what
    a row is worth (#2542)."""
    from app.modules.finance.ledger import movement_unit_cost  # local: finance.ledger imports this module
    cost = movement_unit_cost(mv)
    return None if cost is None else float(round(cost, 4))


def _movement_value(mv) -> Optional[float]:
    """What moved, at cost: quantity_change is tablets, so the tablet cost is the one that values it."""
    per_tablet = _per_tablet(mv)
    if per_tablet is None:
        return None
    return money_float(money_round(D(mv.quantity_change) * D(per_tablet)))


def recent_movements(db: Session, branch_id: Optional[int], limit: int = 50) -> list:
    q = (
        db.query(StockMovement)
        .options(joinedload(StockMovement.medicine), joinedload(StockMovement.branch), joinedload(StockMovement.user), joinedload(StockMovement.batch))
        .order_by(StockMovement.created_at.desc())
    )
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    return q.limit(limit).all()


DEFAULT_BATCH_PAGE = 200


def _batch_filters(q, today: date, branch_id: Optional[int], search: str, status: str):
    """Branch, text and status filters for the batch list (status follows the row's own `status` field)."""
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    # A deleted medicine (is_active False) disappears from the inventory list; its batches and movements stay in the database.
    q = q.join(Medicine, Medicine.id == MedicineBatch.medicine_id).filter(Medicine.is_active == True)  # noqa: E712
    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        q = q.filter(
            or_(
                Medicine.name_en.ilike(like, escape="\\"),
                fold_match(Medicine.name_ar, term),
                Medicine.barcode.ilike(like, escape="\\"),
                MedicineBatch.batch_number.ilike(like, escape="\\"),
            )
        )
    if status == "active":
        q = q.filter(MedicineBatch.status == "active", MedicineBatch.expiry_date > today)
    elif status == "expired":
        q = q.filter(or_(MedicineBatch.status == "expired", and_(MedicineBatch.status == "active", MedicineBatch.expiry_date <= today)))
    elif status not in ("", "all"):
        q = q.filter(MedicineBatch.status == status)
    return q


def inventory_overview(
    branch_id: Optional[int],
    db: Session,
    current_user: User,
    batch_limit: int = DEFAULT_BATCH_PAGE,
    batch_offset: int = 0,
    batch_search: str = "",
    batch_status: str = "all",
):
    """Valuation and reorder suggestions always cover every batch; only the `batches` list is paged."""
    if branch_id is not None and db.query(Branch.id).filter(Branch.id == branch_id).first() is None:
        raise ApiError(404, "branch_not_found", "Branch not found.")
    today = clock.today()
    valuation = valuation_summary(db, branch_id, today, current_user)

    base = _batch_filters(db.query(MedicineBatch), today, branch_id, batch_search, batch_status)
    total = base.order_by(None).count()
    page = (
        base.options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch), joinedload(MedicineBatch.supplier))
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
        .limit(batch_limit)
        .offset(batch_offset)
        .all()
    )

    suggestions = reorder_suggestions(db, branch_id, today)
    if not can_see_cost(current_user):  # roles that sell without seeing costs do not see supplier quotes either
        for sg in suggestions:
            for k in ("best_unit_price", "estimated_cost_best", "best_unit_price_per_tablet", "best_tablets_per_box"):
                sg[k] = None
    return {
        "valuation": valuation,
        "reorder_suggestions": suggestions,
        "batches": [overview_batch_row(b, today, show_cost=can_see_cost(current_user)) for b in page],
        "batches_total": total,
        "movements": [movement_row(mv) for mv in recent_movements(db, branch_id)],
    }


def _pick_batch(db: Session, payload: StockAdjustmentIn, today: date) -> Optional[MedicineBatch]:
    """The batch an adjustment without batch_id applies to: the first-to-expire batch that can take it.
    Stock added goes onto a live batch; stock removed comes from a live batch with enough units first,
    and only then from any batch (e.g. expired stock that is being written off)."""
    base = db.query(MedicineBatch).filter(
        MedicineBatch.medicine_id == payload.medicine_id, MedicineBatch.branch_id == payload.branch_id
    )
    order = (MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    live = base.filter(MedicineBatch.status == "active", MedicineBatch.expiry_date > today)
    if payload.movement_type == "adjustment_in":
        return live.order_by(*order).first() or base.order_by(*order).first()
    return (
        live.filter(MedicineBatch.quantity >= payload.quantity).order_by(*order).first()
        or base.filter(MedicineBatch.quantity >= payload.quantity).order_by(*order).first()
        or base.order_by(*order).first()
    )


def adjust_inventory(payload: StockAdjustmentIn, db: Session, current_user: User):
    today = clock.today()
    # The adjustment books its own ledger entry on today's date, so a closed month must refuse it before anything is
    # written (#2145 G7). Guarded on the movement's own day, like every other writer: a month the owner closed keeps
    # the figures it was closed with.
    from app.modules.finance.period_close import assert_expense_day_open  # local: finance.ledger imports this module
    assert_expense_day_open(db, today, "The accounting month this adjustment is booked in is closed. The owner can reopen it to record it.")
    if payload.movement_type == "return_supplier":
        # A supplier return is not a shelf correction: it owes a credit note against what we still owe that
        # supplier, and this screen knows neither the supplier nor the credit. Booked here it took the stock off
        # the shelf, told the stock ledger it was a supplier return, and left the payable untouched - the owner
        # then pays for goods that went back. The supplier page books it in full (POST /api/suppliers/{id}/returns).
        raise ApiError(
            400,
            "use_supplier_return",
            "Return stock to a supplier from that supplier's page: it books the credit note against what you owe them. "
            "The stock adjustment screen only corrects the shelf.",
        )
    with WRITE_LOCK:
        if payload.batch_id:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == payload.batch_id).first()
        else:
            batch = _pick_batch(db, payload, today)
        if not batch:
            raise ApiError(404, "batch_not_found", "Matching batch not found in this branch.")
        require_own_branch(current_user, batch.branch_id)
        if batch.medicine_id != payload.medicine_id or batch.branch_id != payload.branch_id:
            raise ApiError(400, "batch_mismatch", "This batch does not belong to that medicine and branch.")

        # An adjustment moves the shelf and the books in one step, and it answered to no limit at all: a pharmacist
        # could add 200 units and create 26,400.08 of stock and income out of nothing (#1972), or write off 1,320.00
        # (#1803), with no document and no approval. The stock count screen already answers "how big is too big" with
        # two owner-settable limits, so this screen asks the same question the same way instead of inventing a third
        # rule. The owner is never held back; every other role waits for them. Checked before anything is written.
        if payload.movement_type in ("adjustment_in", "adjustment_out", "damage"):
            planned = payload.quantity if payload.movement_type == "adjustment_in" else -payload.quantity
            verdict = stocktake_approval.requires_owner(db, current_user, [
                (D(batch.quantity), D(batch.quantity + planned), batch.purchase_price),
            ])
            if verdict["needs_approval"]:
                raise ApiError(400, "adjustment_needs_approval",
                               f"This adjustment moves {verdict['gross_value']:.2f} of stock value, over the owner's "
                               f"limit. The owner has to record it.")

        # A manual increase is stock with no document behind it, so it also answers the owner's quantity limit:
        # over it the increase waits for him, and when he does it himself it goes through and leaves a review line
        # (#1972). Two different limits on the same screen, both checked before any write: the guard above asks what
        # the adjustment is worth, this one asks how much of the shelf it adds. Neither replaces the other.
        assessment = None
        if payload.movement_type == "adjustment_in":
            if batch.status in ("expired", "disposed", "returned") or batch.expiry_date <= today:
                raise ApiError(400, "batch_not_active", "Cannot add stock onto an expired, disposed, or returned batch.")
            # the quantity limit: over it a non-owner waits, and the owner's own increase goes through and leaves
            # the review line. Checked before the update, so a refusal leaves the balance exactly as it was.
            assessment = increase_approval.refuse_if_needed(db, current_user, batch, payload.quantity,
                                                            allow_large=payload.allow_large_stock_increase)
            delta = payload.quantity
            db.execute(
                update(MedicineBatch)
                .where(MedicineBatch.id == batch.id)
                .values(quantity=MedicineBatch.quantity + delta)
            )
        elif payload.movement_type in ("adjustment_out", "damage"):
            res = db.execute(
                update(MedicineBatch)
                .where(MedicineBatch.id == batch.id, MedicineBatch.quantity >= payload.quantity)
                .values(quantity=MedicineBatch.quantity - payload.quantity)
            )
            if res.rowcount != 1:
                raise ApiError(400, "stock_insufficient", f"Cannot deduct {payload.quantity}; batch only has {batch.quantity}.")
            delta = -payload.quantity
        else:
            raise ApiError(400, "movement_type_invalid", "Unsupported movement_type.")

        db.add(
            StockMovement(
                medicine_id=batch.medicine_id,
                batch_id=batch.id,
                branch_id=batch.branch_id,
                movement_type=payload.movement_type,
                # this screen is a person correcting the shelf, and the ledger books a gain found here against 6900;
                # opening stock carries its own reference type and is not a correction (#1516)
                reference_type="ADJUSTMENT",
                **ledger_row(batch.medicine, delta),
                **movement_cost(batch.purchase_price, batch.medicine),
                reason=payload.reason or payload.movement_type,
                user_id=current_user.id,
            )
        )
        if payload.movement_type == "damage":
            db.add(
                Expense(
                    branch_id=batch.branch_id,
                    category="damage_loss",
                    description=f"Damaged stock write-off ({payload.quantity} units, batch {batch.batch_number})",
                    amount=money_for_column(Expense.amount, D(payload.quantity) * D(batch.purchase_price)),
                    payment_method="internal",
                    expense_date=today,
                    recorded_by=current_user.id,
                )
            )

        log_audit(
            db,
            "STOCK_ADJUSTED",
            "batch",
            str(batch.id),
            f"{payload.movement_type}: {delta:+d} units on batch {batch.batch_number}",
            user=current_user,
        )
        if assessment and assessment["over_limit"]:
            # who, when, from -> to, and the reason when one was given: the line an owner reads when the shelf moved
            # without a document (#1972)
            log_audit(
                db,
                "STOCK_INCREASE_OVER_LIMIT",
                "batch",
                str(batch.id),
                f"manual increase on batch {batch.batch_number}: {assessment['current_quantity']:.0f} -> "
                f"{assessment['new_quantity']:.0f} units (+{assessment['increase']:.0f}, over the "
                f"{assessment['limit_pct']:.0f}% limit, approved above it)"
                + (f" - reason: {payload.reason}" if payload.reason else ""),
                user=current_user,
                severity="warning",
            )
        db.commit()
        db.refresh(batch)
        return {"status": "ok", "batch_id": batch.id, "new_quantity": batch.quantity}


def apply_stocktake(items: List[StocktakeItemIn], db: Session, current_user: User):
    results = []
    if not items:
        raise ApiError(400, "stocktake_empty", "Enter a count for at least one batch.")
    # The count books its net variance into the ledger on the day it happens (ledger.STOCK_LOSS_MOVEMENTS), so a
    # closed month must refuse it before anything is written (#2145 G8). Guarded on the movement's own day, like the
    # shelf adjustment: a month the owner closed keeps the figures it was closed with.
    from app.modules.finance.period_close import assert_expense_day_open  # local: finance.ledger imports this module
    assert_expense_day_open(db, clock.today(), "The accounting month this count is booked in is closed. The owner can reopen it to record it.")
    seen = {}
    for i in items:  # the same line twice is harmless (dropped); two different counts for one batch cannot both be right
        if i.batch_id in seen and (seen[i.batch_id].physical_quantity, seen[i.batch_id].expected_quantity) != (i.physical_quantity, i.expected_quantity):
            raise ApiError(400, "stocktake_duplicate_batch", "The same batch appears twice in the count with different quantities.")
        seen.setdefault(i.batch_id, i)
    items = list(seen.values())
    with WRITE_LOCK:
        # FOR UPDATE on PostgreSQL: without it a sale committed between this read and the write below is
        # overwritten by the counted number (SQLite serialises writers through WRITE_LOCK already).
        # populate_existing: the count flow already read these batches (the approval check touches l.batch),
        # so the row lock alone returns the STALE cached object and the drift rule below keeps nothing.
        found = {
            b.id: b
            for b in db.query(MedicineBatch)
            .filter(MedicineBatch.id.in_({i.batch_id for i in items}))
            .with_for_update()
            .populate_existing()
            .all()
        }
        for item in items:  # check everything first so a bad row does not leave a half-applied count
            if item.batch_id not in found:
                raise ApiError(404, "batch_not_found", f"Batch #{item.batch_id} not found.")
            if not in_own_branch(current_user, found[item.batch_id].branch_id):
                raise ApiError(403, "branch_forbidden", "You can only count stock in your own branch.")
        # a screen that sends the quantity it showed (expected_quantity) keeps sales made while people were counting:
        # the batch becomes counted + (system now - shown), the same rule the scan counts use
        target = {i.batch_id: (i.physical_quantity if i.expected_quantity is None
                               else max(0, i.physical_quantity + found[i.batch_id].quantity - i.expected_quantity)) for i in items}
        # the opened box's tablets follow the same drift rule; None means the caller did not count them
        target_loose = {}
        for i in items:
            b = found[i.batch_id]
            if i.physical_loose is None:
                target_loose[i.batch_id] = None
            elif i.expected_loose is None:
                target_loose[i.batch_id] = i.physical_loose
            else:
                target_loose[i.batch_id] = max(0, i.physical_loose + (b.loose_units or 0) - i.expected_loose)
        # A count of whole boxes plus loose tablets is one stock figure: fold the tablets into boxes so a
        # full box is never stored as loose tablets, where a box sale cannot reach it (#1469). 1 box and
        # 40 loose of a pack of 30 is 2 boxes and 10 loose, not 1 and 40.
        for i in items:
            if target_loose[i.batch_id] is None:
                continue
            pack = tablets_per_box(found[i.batch_id].medicine)
            target[i.batch_id], target_loose[i.batch_id] = divmod(target[i.batch_id] * pack + target_loose[i.batch_id], pack)
        for item in items:
            if found[item.batch_id].status in ("disposed", "returned") and target[item.batch_id] > found[item.batch_id].quantity:
                raise ApiError(400, "batch_not_active", "A disposed or returned batch cannot get stock back through a stocktake.")
        stocktake_approval.refuse_if_needed(db, current_user, [
            stocktake_approval.boxes_equivalent(found[i.batch_id], target[i.batch_id], target_loose[i.batch_id],
                                                found[i.batch_id].quantity, found[i.batch_id].quantity)
            if target_loose[i.batch_id] is not None
            else (found[i.batch_id].quantity, target[i.batch_id], found[i.batch_id].purchase_price)
            for i in items])
        branches = {found[i.batch_id].branch_id for i in items}
        session = StocktakeSession(branch_id=branches.pop() if len(branches) == 1 else None, created_by=current_user.id,
                                   lines_counted=len(items))
        db.add(session)
        db.flush()  # the id is needed on the movements
        net_units, net_value = 0, Decimal("0")
        for item in items:
            batch = found[item.batch_id]
            diff = target[item.batch_id] - batch.quantity
            loose_target = target_loose[item.batch_id]
            loose_now = batch.loose_units or 0
            loose_diff = 0 if loose_target is None else loose_target - loose_now
            pack = tablets_per_box(batch.medicine)
            session.lines.append(StocktakeLine(
                batch_id=batch.id, medicine_id=batch.medicine_id, system_quantity=batch.quantity,
                counted_quantity=target[item.batch_id], variance=diff, unit_cost=batch.purchase_price, reason=item.reason,
                system_loose_units=loose_now, counted_loose_units=loose_now if loose_target is None else loose_target,
                variance_loose_units=loose_diff,
            ))
            if diff == 0 and loose_diff == 0:
                continue
            net_units += diff  # whole boxes; the tablets of an opened box are on the line and in the value
            net_value += (D(diff) + D(loose_diff) / D(pack)) * D(batch.purchase_price)
            batch.quantity = target[item.batch_id]
            if loose_target is not None:
                batch.loose_units = loose_target
            if diff:
                db.add(
                    StockMovement(
                        medicine_id=batch.medicine_id,
                        batch_id=batch.id,
                        branch_id=batch.branch_id,
                        movement_type="stocktake",
                        **ledger_row(batch.medicine, diff),
                        **movement_cost(batch.purchase_price, batch.medicine),
                        reference_type="STOCKTAKE",
                        reference_id=session.id,
                        reason=item.reason,
                        user_id=current_user.id,
                    )
                )
            if loose_diff:
                # tablets: the change is already in tablets and the pack goes on the row so the ledger can read it
                db.add(
                    StockMovement(
                        medicine_id=batch.medicine_id,
                        batch_id=batch.id,
                        branch_id=batch.branch_id,
                        movement_type="stocktake",
                        quantity_change=loose_diff,
                        units_per_box=pack,
                        **movement_cost(batch.purchase_price, batch.medicine),
                        reference_type="STOCKTAKE",
                        reference_id=session.id,
                        reason=item.reason,
                        user_id=current_user.id,
                    )
                )
            results.append({"batch_id": batch.id, "variance": diff, "new_quantity": batch.quantity,
                            "variance_loose": loose_diff, "new_loose_units": batch.loose_units or 0})
        session.lines_with_variance = len(results)
        session.variance_units = net_units
        session.variance_value = money_float(net_value)
        log_audit(db, "STOCKTAKE_APPLIED", "inventory", str(session.id), f"Stocktake #{session.id}: counted {len(items)} batches, adjusted {len(results)}.", user=current_user)
        db.commit()
    return {"adjusted_count": len(results), "results": results, "session_id": session.id}


def _expiry_bucket_key(expiry_date: date, status: str, today: date) -> str:
    """One classification rule for both the page rows and the summary, so they can never drift apart.
    Expiry day itself counts as expired (FEFO stops allocating it the same morning)."""
    days_left = (expiry_date - today).days
    if status in ("disposed", "returned"):
        return "disposed_or_returned"
    if days_left <= 0 or status == "expired":
        return "expired"
    if days_left <= 30:
        return "critical_30"
    if days_left <= 90:
        return "warning_90"
    return "safe"


def _expiry_cost(qty, loose, tpb, price) -> Decimal:
    """Cost of a batch's remaining stock: whole boxes plus the loose tablets of an opened box
    (a fraction of a box at the same price per box)."""
    tpb = max(1, tpb or 1)
    return (D(qty) + D(loose or 0) / D(tpb)) * D(price)


def _batch_cost(b: MedicineBatch) -> Decimal:
    tpb = tablets_per_box(b.medicine) if b.medicine is not None else 1
    return _expiry_cost(b.quantity, b.loose_units, tpb, b.purchase_price)


def list_expirations(response: Response, branch_id: Optional[int], limit: Optional[int], offset: int, days: Optional[int], db: Session, current_user: User):
    """Batches with stock, soonest expiry first.

    The page query selects only the columns the page shows (no ORM entities, no per-row lazy
    loads). `counts` always describe the whole filtered set, not just the requested page."""
    today = clock.today()
    # Cost follows the same rule as medicines and supplier quotes: roles that sell without
    # seeing costs (assistant, cashier, delivery) get the batch list without its money, even
    # when the owner granted them this page. The see_profit grant still wins.
    show_cost = can_see_cost(current_user)
    # an opened box leaves loose tablets with quantity 0: they still expire, so they stay on the page
    flt = [or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0)]
    if branch_id:
        flt.append(MedicineBatch.branch_id == branch_id)
    if days is not None:
        flt.append(MedicineBatch.expiry_date <= today + timedelta(days=days))
    base_q = db.query(MedicineBatch).filter(*flt)

    total = base_q.count()
    response.headers["X-Total-Count"] = str(total)

    # The summary covers the WHOLE filtered set, like X-Total-Count does. Deriving it from the page
    # below made the KPI cards shrink to the current slice whenever a caller paginated.
    # Bucket COUNTS come from one SQL pass of conditional sums (the same boundaries as
    # _expiry_bucket_key): the old code loaded every batch row into Python just to count them
    # (60k rows -> ~1 s and the lion's share of the response time on a big inventory).
    not_closed = ~MedicineBatch.status.in_(("disposed", "returned"))
    expired_c = and_(not_closed, or_(MedicineBatch.expiry_date <= today, MedicineBatch.status == "expired"))
    crit_c = and_(not_closed, MedicineBatch.status != "expired",
                  MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= today + timedelta(days=30))
    warn_c = and_(not_closed, MedicineBatch.status != "expired",
                  MedicineBatch.expiry_date > today + timedelta(days=30), MedicineBatch.expiry_date <= today + timedelta(days=90))
    safe_c = and_(not_closed, MedicineBatch.status != "expired", MedicineBatch.expiry_date > today + timedelta(days=90))
    c_exp, c_crit, c_warn, c_safe = db.query(
        func.coalesce(func.sum(case((expired_c, 1), else_=0)), 0),
        func.coalesce(func.sum(case((crit_c, 1), else_=0)), 0),
        func.coalesce(func.sum(case((warn_c, 1), else_=0)), 0),
        func.coalesce(func.sum(case((safe_c, 1), else_=0)), 0),
    ).select_from(MedicineBatch).filter(*flt).one()
    counts = {"expired": int(c_exp), "critical_30": int(c_crit), "warning_90": int(c_warn), "safe": int(c_safe)}

    # The money totals only involve expired/critical/warning rows - a small subset - so only those
    # are loaded, and per-row money_float rounding stays byte-identical to the old Python loop.
    expired_value, near_expiry_value = Decimal("0"), Decimal("0")
    value_rows = base_q.with_entities(
        MedicineBatch.expiry_date, MedicineBatch.status, MedicineBatch.quantity, MedicineBatch.loose_units,
        MedicineBatch.purchase_price, Medicine.strips_per_box, Medicine.tablets_per_strip,
    ).outerjoin(Medicine, Medicine.id == MedicineBatch.medicine_id).filter(or_(expired_c, crit_c, warn_c)).all()
    for exp_date, b_status, qty, loose, price, spb, tps in value_rows:
        tpb = max(1, spb or 1) * max(1, tps or 1)
        row_value = D(money_float(_expiry_cost(qty, loose, tpb, price)))
        if _expiry_bucket_key(exp_date, b_status, today) == "expired":
            expired_value += row_value
        else:
            near_expiry_value += row_value

    q = (
        db.query(
            MedicineBatch.id, MedicineBatch.medicine_id, MedicineBatch.batch_number, MedicineBatch.expiry_date,
            MedicineBatch.quantity, MedicineBatch.loose_units, MedicineBatch.purchase_price, MedicineBatch.status,
            MedicineBatch.supplier_id,
            Medicine.name_en, Medicine.name_ar, Medicine.barcode, Medicine.strips_per_box, Medicine.tablets_per_strip,
            Branch.name_en, Branch.name_ar, Supplier.name_en,
        )
        .outerjoin(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .outerjoin(Branch, Branch.id == MedicineBatch.branch_id)
        .outerjoin(Supplier, Supplier.id == MedicineBatch.supplier_id)
        .filter(*flt)
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if offset:
        q = q.offset(offset)
    if limit is not None:
        q = q.limit(limit)
    rows = q.all()

    buckets = {"expired": [], "critical_30": [], "warning_90": [], "safe": [], "disposed_or_returned": []}
    for (bid, med_id, batch_no, expiry, qty, loose, price, status, sup_id,
         med_en, med_ar, barcode, spb, tps, br_en, br_ar, sup_en) in rows:
        days_left = (expiry - today).days
        tpb = max(1, spb or 1) * max(1, tps or 1)
        rec = {
            "id": bid,
            "medicine_id": med_id,
            "medicine_name_en": med_en or "",
            "medicine_name_ar": med_ar or "",
            "barcode": barcode or "",
            "branch_name_en": br_en or "",
            "branch_name_ar": br_ar or "",
            "supplier_name": sup_en or "",
            # the id, not only the name: a lot with no supplier cannot go back to one, and the page has to know that
            # before the pharmacist clicks "return" (#1787)
            "supplier_id": sup_id,
            "batch_number": batch_no,
            "expiry_date": expiry.isoformat(),
            "days_left": days_left,
            # an opened box holds no whole boxes but still holds tablets: both numbers travel with their unit, so the
            # page the owner decides disposal from cannot show an opened box as nothing
            "quantity": qty,
            "unit": "box",
            "loose_units": loose or 0,
            "loose_unit": "tablet",
            "units_per_box": tpb,
            "status": "expired" if (days_left <= 0 and status == "active") else status,
        }
        if show_cost:
            rec["cost_value"] = money_float(_expiry_cost(qty, loose, tpb, price))
        buckets[_expiry_bucket_key(expiry, status, today)].append(rec)

    result_counts = {
        "expired": counts["expired"],
        "critical_30": counts["critical_30"],
        "warning_90": counts["warning_90"],
        "safe": counts["safe"],
    }
    if show_cost:
        result_counts["expired_value"] = money_float(expired_value)
        result_counts["near_expiry_value"] = money_float(near_expiry_value)
    return {"counts": result_counts, "buckets": buckets}


def handle_expired_batch(batch_id: int, action: str, reason: str, db: Session, current_user: User):
    with WRITE_LOCK:
        batch = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first()
        if not batch:
            raise ApiError(404, "batch_not_found", "Batch not found.")
        if not in_own_branch(current_user, batch.branch_id):
            raise ApiError(404, "batch_not_found", "Batch not found.")  # another branch's stock is not visible to staff
        if action == "return_supplier" and not batch.supplier_id:
            # nothing to credit and nobody to credit: the stock left the shelf, the lot was marked returned, and the
            # only trace was a movement with no reference - 225.00 of value gone with no document (#1787). A lot with
            # no supplier is ordinary (catalogue opening stock, a branch transfer), and disposal already books the
            # loss, so the refusal names it instead of pretending a supplier was paid back.
            raise ApiError(400, "batch_has_no_supplier",
                           f"Batch {batch.batch_number} has no supplier on it; nothing could be credited. Dispose of it instead, so the loss is recorded.")
        qty = batch.quantity
        loose = batch.loose_units or 0
        # the money below counts the loose tablets of an opened box at a fraction of the box price, so every line
        # that names a count has to name them too, or the credit note and the disposal expense read as one price
        # per box for a quantity that does not cover their own amount
        loose_note = f" + {loose} loose tablets" if loose else ""
        if qty <= 0 and loose <= 0:
            raise ApiError(400, "batch_empty", "Batch already has zero stock.")

        loss_val = money_round(_batch_cost(batch))
        new_status = "disposed" if action == "dispose" else "returned"
        # Conditional UPDATE: clear exactly the stock read above. Without the process-wide
        # WRITE_LOCK (PostgreSQL) two concurrent actions could otherwise both book the loss.
        res = db.execute(
            update(MedicineBatch)
            .where(MedicineBatch.id == batch_id, MedicineBatch.quantity == qty, MedicineBatch.loose_units == loose)
            .values(quantity=0, loose_units=0, status=new_status)
        )
        if res.rowcount != 1:
            db.rollback()
            raise ApiError(409, "batch_changed", "Batch stock changed while handling it; refresh and retry.")
        db.refresh(batch)

        sup = None
        if action == "return_supplier" and batch.supplier_id:
            # same lock + fresh read as the other balance writers: an unlocked cached balance races them
            sup = db.query(Supplier).filter(Supplier.id == batch.supplier_id).with_for_update().populate_existing().first()

        db.add(
            StockMovement(
                medicine_id=batch.medicine_id,
                batch_id=batch.id,
                branch_id=batch.branch_id,
                movement_type="disposal" if action == "dispose" else "return_supplier",
                **ledger_row(batch.medicine, -qty),
                **movement_cost(batch.purchase_price, batch.medicine),
                reference_type="SUPPLIER_RETURN" if sup else None,
                reference_id=sup.id if sup else None,
                reason=reason or (f"Expired batch {action}" + (f" (+{loose} loose tablets)" if loose else "")),

                user_id=current_user.id,
            )
        )
        if loose > 0:
            # the conditional UPDATE cleared the loose tablets too; book them like a tablet sale does
            # (per-tablet cost), or the ledger loses them while the expense books their value
            tpb = tablets_per_box(batch.medicine) if batch.medicine is not None else 1
            db.add(
                StockMovement(
                    medicine_id=batch.medicine_id,
                    batch_id=batch.id,
                    branch_id=batch.branch_id,
                    movement_type="disposal" if action == "dispose" else "return_supplier",
                    quantity_change=-loose,
                    units_per_box=tpb,
                    **movement_cost(batch.purchase_price, batch.medicine),
                    reference_type="SUPPLIER_RETURN" if sup else None,
                    reference_id=sup.id if sup else None,
                    reason=(reason or f"Expired batch {action}") + f" ({loose} loose tablets)",
                    user_id=current_user.id,
                )
            )
        if action == "dispose":
            db.add(
                Expense(
                    branch_id=batch.branch_id,
                    category="damage_loss",
                    description=f"Expired batch disposal ({batch.batch_number}, {qty} units{loose_note})",
                    amount=money_for_column(Expense.amount, loss_val),
                    payment_method="internal",
                    expense_date=clock.today(),
                    recorded_by=current_user.id,
                )
            )
        elif sup:
            # Same money treatment as the supplier-return flow (suppliers_service.return_to_supplier): the goods AND
            # the tax the receipt loaded onto them come back, the full return value becomes a credit note, and only
            # the part covered by the balance we still owe is applied to it, the rest stays as unapplied credit
            # instead of vanishing. The tax share is the shared rule, never this screen's own arithmetic (#1878).
            tax_share = tax_share_of_return(db, batch, loss_val)
            total_back = loss_val + tax_share
            bal = D(sup.balance_due)
            applied = min(total_back, bal) if bal > Decimal("0") else Decimal("0")
            seq_val = next_sequence_number(db, "credit_note", start_at=0)
            db.add(
                SupplierCreditNote(
                    credit_number=f"CN-{clock.today().year}-{seq_val:04d}",
                    supplier_id=sup.id,
                    batch_id=batch.id,
                    purchase_order_id=batch.purchase_order_id,
                    medicine_id=batch.medicine_id,
                    quantity=qty,
                    amount=money_for_column(SupplierCreditNote.amount, loss_val),
                    tax_amount=money_for_column(SupplierCreditNote.tax_amount, tax_share),
                    applied_amount=money_for_column(SupplierCreditNote.applied_amount, applied),
                    reason=(reason or f"Expired batch {action}") + loose_note,
                    created_by=current_user.id,
                )
            )
            sup.balance_due = money_float(bal - applied)

        log_audit(db, f"BATCH_{action.upper()}", "batch", str(batch.id), f"{action} {qty} units of {batch.batch_number}", user=current_user)
        db.commit()
        # the action clears boxes and, if the box was opened, its loose tablets; the ledger books tablets. Name both
        # so a caller never has to multiply by the pack to compare one with the other (#1631). `cleared_quantity`
        # stays as the count of whole boxes older callers already read.
        cleared_tpb = tablets_per_box(batch.medicine) if batch.medicine is not None else 1
        return {
            "status": batch.status,
            "cleared_quantity": qty,
            "cleared_boxes": qty,
            "cleared_loose_tablets": loose,
            "cleared_tablets": qty * cleared_tpb + loose,
        }


def _session_row(s: StocktakeSession, user: User) -> dict:
    row = {
        "id": s.id,
        "branch_id": s.branch_id,
        "branch_name_en": s.branch.name_en if s.branch else "",
        "branch_name_ar": s.branch.name_ar if s.branch else "",
        "created_by_en": s.user.full_name_en if s.user else "",
        "created_by_ar": s.user.full_name_ar if s.user else "",
        "created_at": s.created_at.isoformat() if s.created_at else None,
        "lines_counted": s.lines_counted,
        "lines_with_variance": s.lines_with_variance,
        "variance_units": s.variance_units,
    }
    if can_see_profit(user):
        row["variance_value"] = money_float(D(s.variance_value))
    return row


def list_stocktakes(response: Response, branch_id: Optional[int], limit: int, offset: int, db: Session, current_user: User):
    """Applied stock counts, newest first. Anyone but the owner sees their own branch only."""
    q = db.query(StocktakeSession).options(joinedload(StocktakeSession.branch), joinedload(StocktakeSession.user))
    if branch_id:
        q = q.filter(StocktakeSession.branch_id == branch_id)
    if not in_own_branch(current_user, None) and current_user.branch_id is not None:
        q = q.filter(StocktakeSession.branch_id == current_user.branch_id)
    response.headers["X-Total-Count"] = str(q.count())
    rows = q.order_by(StocktakeSession.id.desc()).offset(offset).limit(limit).all()
    return [_session_row(s, current_user) for s in rows]


def get_stocktake(session_id: int, db: Session, current_user: User):
    """One count with every line (system quantity, counted, variance, reason): the variance report."""
    s = (
        db.query(StocktakeSession)
        .options(joinedload(StocktakeSession.branch), joinedload(StocktakeSession.user))
        .filter(StocktakeSession.id == session_id)
        .first()
    )
    if not s or (s.branch_id is not None and not in_own_branch(current_user, s.branch_id)):
        raise ApiError(404, "stocktake_not_found", "Stocktake not found.")
    out = _session_row(s, current_user)
    show_cost = can_see_profit(current_user)
    lines = []
    for ln in sorted(s.lines, key=lambda x: (x.variance == 0, x.id)):
        med, batch = ln.medicine, ln.batch
        row = {
            "batch_id": ln.batch_id,
            "batch_number": batch.batch_number if batch else "",
            "medicine_id": ln.medicine_id,
            "medicine_name_en": med.name_en if med else "",
            "medicine_name_ar": med.name_ar if med else "",
            "system_quantity": ln.system_quantity,
            "counted_quantity": ln.counted_quantity,
            "variance": ln.variance,
            # the opened box's tablets, beside the boxes and never added to them
            "system_loose_units": ln.system_loose_units or 0,
            "counted_loose_units": ln.counted_loose_units or 0,
            "variance_loose_units": ln.variance_loose_units or 0,
            "reason": ln.reason,
        }
        if show_cost:
            pack = tablets_per_box(med) if med is not None else 1
            row["variance_value"] = money_float((D(ln.variance) + D(ln.variance_loose_units or 0) / D(pack)) * D(ln.unit_cost))
        lines.append(row)
    out["lines"] = lines
    return out
