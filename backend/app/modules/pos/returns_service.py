"""Return invoices (rules, queries, transactions; the HTTP routes are in `api/returns.py`): give back some or all of the items of a sale.

Every return puts the stock back, pays back the money (the same way the sale was paid)
and is counted in the shift figures and the employee report. Delivery cannot make returns.
"""
from datetime import timedelta
from decimal import Decimal
from typing import Optional
from sqlalchemy import update
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.errors import ApiError
from app.core.database import WRITE_LOCK
from app.models import (
    Customer,
    Medicine,
    MedicineBatch,
    Sale,
    SaleItem,
    SaleReturn,
    SaleReturnItem,
    StockMovement,
    User,
)
from app.core.permissions import has_role
from app.schemas import ReturnInvoiceCreate, SaleReturnCreate
from app.core.security import in_own_branch, log_audit
from app.shared.services import D, money_float, money_round, restore_tablets, tablets_per_box

# admin, shift manager (counts as pharmacist), pharmacist and assistant (counts as cashier)
RETURN_ROLES = ["admin", "pharmacist", "cashier"]


def returned_so_far(db: Session, sale_item_id: int) -> tuple:
    rows = db.query(SaleReturnItem.quantity, SaleReturnItem.amount).filter(SaleReturnItem.sale_item_id == sale_item_id).all()
    return sum(r[0] for r in rows), sum((D(r[1]) for r in rows), Decimal("0"))


def _serialize_return(r: SaleReturn) -> dict:
    return {
        "id": r.id,
        "sale_id": r.sale_id,
        "invoice_number": r.sale.invoice_number if r.sale else "",
        "return_number": f"RET-{r.id:05d}",
        "branch_id": r.branch_id,
        "user_id": r.user_id,
        "user_name_en": r.user.full_name_en if r.user else "",
        "user_name_ar": r.user.full_name_ar if r.user else "",
        "refund_method": r.refund_method,
        "refund_amount": r.refund_amount,
        "reason": r.reason,
        "created_at": r.created_at.isoformat(),
        "items": [
            {
                "sale_item_id": i.sale_item_id,
                "medicine_id": i.medicine_id,
                "medicine_name_en": i.medicine.name_en if i.medicine else "",
                "medicine_name_ar": i.medicine.name_ar if i.medicine else "",
                "unit": i.unit or "box",
                "unit_price": i.unit_price,
                "quantity": i.quantity,
                "amount": i.amount,
            }
            for i in r.items
        ],
    }


def _plan_sale_refund(db: Session, sale: Sale, wanted: dict) -> list:
    """Check every wanted line first and return [(sale item, quantity, refund amount)]. Changes nothing.

    What the customer paid (total_amount) already has the invoice discount and the tax in it, so each line is
    refunded by its share of the invoice total, not by its bare line total."""
    items_by_id = {it.id: it for it in sale.items}
    lines_sum = sum((D(i.line_total) for i in sale.items), Decimal("0"))
    paid_total = D(sale.total_amount)

    def full_refund_of(it) -> Decimal:
        if lines_sum <= 0:
            return Decimal("0")
        return money_round(paid_total * D(it.line_total) / lines_sum)

    plan = []
    for item_id, qty in wanted.items():
        it = items_by_id.get(item_id)
        if not it:
            raise ApiError(400, "return_item_not_on_invoice", "Item does not belong to this invoice.")
        done_qty, done_amount = returned_so_far(db, it.id)
        left = it.quantity - done_qty
        if qty > left:
            raise ApiError(400, "return_quantity_exceeds", f"Cannot return {qty} of {it.medicine_name_en}: only {left} left to return.")
        full = full_refund_of(it)
        if qty == left:
            amount = full - done_amount  # last piece takes the rounding rest
        else:
            amount = money_round(full * D(qty) / D(it.quantity))
        plan.append((it, qty, max(Decimal("0"), amount)))

    # when this return gives back the very last piece, the sum of all returns must equal what was paid
    qty_left_after = {i.id: i.quantity - returned_so_far(db, i.id)[0] - wanted.get(i.id, 0) for i in sale.items}
    if all(v <= 0 for v in qty_left_after.values()) and plan:
        already = sum((D(r.refund_amount) for r in db.query(SaleReturn).filter(SaleReturn.sale_id == sale.id).all()), Decimal("0"))
        delta = paid_total - already - sum((a for _, _, a in plan), Decimal("0"))
        it0, q0, a0 = plan[-1]
        plan[-1] = (it0, q0, max(Decimal("0"), a0 + delta))
    return plan


def _put_sale_item_back(db: Session, it, qty: int) -> None:
    """Return the quantity to the batch the item was sold from (tablets go back as loose units)."""
    if not it.batch_id:
        return
    if (it.unit or "box") == "tablet":
        rb = db.query(MedicineBatch).filter(MedicineBatch.id == it.batch_id).first()
        rm = db.query(Medicine).filter(Medicine.id == it.medicine_id).first()
        if rb and rm:
            restore_tablets(rb, qty, tablets_per_box(rm))
    else:
        db.execute(update(MedicineBatch).where(MedicineBatch.id == it.batch_id).values(quantity=MedicineBatch.quantity + qty))


def create_return(db: Session, current_user: User, sale_id: int, payload: SaleReturnCreate) -> dict:
    """Give back items of one sale."""
    with WRITE_LOCK:
        sale = (
            db.query(Sale)
            .options(joinedload(Sale.items))
            .filter(Sale.id == sale_id)
            .first()
        )
        if not sale:
            raise ApiError(404, "sale_not_found", "Sale not found.")
        if not in_own_branch(current_user, sale.branch_id):
            raise ApiError(404, "sale_not_found", "Sale not found.")  # another branch's invoice is not visible to staff
        if sale.status != "completed":
            raise ApiError(400, "sale_not_completed", "Only completed sales can have returns.")

        wanted: dict = {}
        for line in payload.items:
            wanted[line.sale_item_id] = wanted.get(line.sale_item_id, 0) + line.quantity
        plan = _plan_sale_refund(db, sale, wanted)

        refund_total = sum((a for _, _, a in plan), Decimal("0"))
        ret = SaleReturn(
            sale_id=sale.id,
            branch_id=sale.branch_id,
            user_id=current_user.id,
            refund_method=sale.payment_method or "cash",
            refund_amount=money_float(refund_total),
            reason=(payload.reason or "")[:255],
        )
        db.add(ret)
        db.flush()

        for it, qty, amount in plan:
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=it.id, medicine_id=it.medicine_id, batch_id=it.batch_id,
                                  unit=it.unit or "box", unit_price=it.unit_price, quantity=qty, amount=money_float(amount)))
            _put_sale_item_back(db, it, qty)
            db.add(
                StockMovement(
                    medicine_id=it.medicine_id,
                    batch_id=it.batch_id,
                    branch_id=sale.branch_id,
                    movement_type="refund",
                    quantity_change=qty,
                    unit_cost=it.unit_cost,
                    reference_type="RETURN",
                    reference_id=ret.id,
                    reason=f"Return on {sale.invoice_number}",
                    user_id=current_user.id,
                )
            )

        # customer: take back a share of the points, lower the debt on credit sales
        if sale.customer_id:
            cust = db.query(Customer).filter(Customer.id == sale.customer_id).first()
            if cust and D(sale.total_amount) > 0:
                share = refund_total / D(sale.total_amount)
                lost_points = int((D(sale.loyalty_points_earned or 0) * share).to_integral_value())
                cust.loyalty_points = max(0, cust.loyalty_points - lost_points)
                if sale.payment_method == "credit":
                    cust.debt_balance = money_float(max(Decimal("0"), D(cust.debt_balance) - refund_total))

        # everything given back: the invoice counts as refunded
        db.flush()
        all_back = all(returned_so_far(db, it.id)[0] >= it.quantity for it in sale.items)
        if all_back:
            sale.status = "refunded"

        log_audit(
            db,
            "SALE_RETURN",
            "sale",
            str(sale.id),
            f"Return of {money_float(refund_total):.2f} EGP on invoice {sale.invoice_number}" + (" (all items back)" if all_back else ""),
            user=current_user,
            severity="warning",
        )
        db.commit()
        db.refresh(ret)
        return _serialize_return(ret)


REFUND_METHODS = ("cash", "card", "instapay", "wallet")



# A no-invoice return is evidence-light: only quantities sold by this branch recently can be
# accepted. The same sold units cannot be returned twice, whether the earlier return had an
# invoice number or was itself invoice-less.
INVOICELESS_RETURN_LOOKBACK_DAYS = 30


def _quantity_in_tablets(quantity: int, unit: Optional[str], tablets_per_box_count: int) -> int:
    return int(quantity) if (unit or "box") == "tablet" else int(quantity) * tablets_per_box_count


def _recent_return_capacity_tablets(db: Session, branch_id: int, medicine_id: int, tablets_per_box_count: int) -> int:
    since = clock.now() - timedelta(days=INVOICELESS_RETURN_LOOKBACK_DAYS)
    sale_rows = (
        db.query(SaleItem.quantity, SaleItem.unit)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(
            Sale.branch_id == branch_id,
            Sale.status.in_(("completed", "refunded")),
            Sale.created_at >= since,
            SaleItem.medicine_id == medicine_id,
        )
        .all()
    )
    sold = sum(_quantity_in_tablets(qty, unit, tablets_per_box_count) for qty, unit in sale_rows)
    if sold <= 0:
        return 0

    # Invoice-backed returns against recent sales consume the same allowance.
    linked_return_rows = (
        db.query(SaleReturnItem.quantity, SaleItem.unit)
        .join(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(
            Sale.branch_id == branch_id,
            Sale.status.in_(("completed", "refunded")),
            Sale.created_at >= since,
            SaleItem.medicine_id == medicine_id,
        )
        .all()
    )
    returned_linked = sum(_quantity_in_tablets(qty, unit, tablets_per_box_count)
                          for qty, unit in linked_return_rows)

    # Invoice-less returns have no sale_item_id to join to; count them by medicine and branch
    # for the same lookback period so repeated requests cannot keep inflating stock.
    unlinked_return_rows = (
        db.query(SaleReturnItem.quantity, SaleReturnItem.unit)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .filter(
            SaleReturn.branch_id == branch_id,
            SaleReturn.sale_id.is_(None),
            SaleReturn.created_at >= since,
            SaleReturnItem.medicine_id == medicine_id,
            SaleReturnItem.sale_item_id.is_(None),
        )
        .all()
    )
    returned_unlinked = sum(_quantity_in_tablets(qty, unit, tablets_per_box_count)
                            for qty, unit in unlinked_return_rows)
    return max(0, sold - returned_linked - returned_unlinked)


def create_return_invoice(db: Session, current_user: User, payload: ReturnInvoiceCreate) -> dict:
    """Return invoice that is not tied to an old sale: the customer brings back any items.
    Stock goes back into a batch, the money goes back by the chosen method."""
    method = (payload.refund_method or "cash").lower()
    if method not in REFUND_METHODS:
        raise ApiError(400, "refund_method_invalid", "Refund method must be cash, card, instapay or wallet.")
    branch_id = payload.branch_id or current_user.branch_id
    if not branch_id:
        raise ApiError(400, "branch_required", "Choose a branch.")
    if current_user.role != "admin" and current_user.branch_id and branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "This is not your branch.")
    can_set_price = has_role(current_user, "admin", "pharmacist")

    with WRITE_LOCK:
        plan = []
        requested_tablets: dict[int, int] = {}
        medicines_by_id: dict[int, Medicine] = {}
        for line in payload.items:
            med = db.query(Medicine).filter(Medicine.id == line.medicine_id).with_for_update().first()
            if not med:
                raise ApiError(404, "medicine_not_found", f"Medicine #{line.medicine_id} not found.")
            unit = (line.unit or "box").lower()
            if unit not in ("box", "tablet"):
                raise ApiError(400, "quantity_invalid", "Unit must be box or tablet.")
            tpb = tablets_per_box(med)
            requested_tablets[med.id] = requested_tablets.get(med.id, 0) + _quantity_in_tablets(line.quantity, unit, tpb)
            medicines_by_id[med.id] = med
            default_price = D(med.selling_price) / D(tpb) if unit == "tablet" else D(med.selling_price)
            price = default_price if line.unit_price is None else D(line.unit_price)
            if abs(price - default_price) > Decimal("0.01") and not can_set_price:
                raise ApiError(403, "refund_price_forbidden", "You cannot change the refund price. Ask the pharmacist or the owner.")

            batch = None
            if line.batch_id:
                batch = db.query(MedicineBatch).filter(MedicineBatch.id == line.batch_id).first()
                if not batch or batch.medicine_id != med.id or batch.branch_id != branch_id:
                    raise ApiError(400, "batch_mismatch", f"That batch does not belong to {med.name_en} in this branch.")
            elif line.batch_number and line.expiry_date:
                if line.expiry_date <= clock.today():
                    raise ApiError(400, "batch_expired", f"{med.name_en} is expired, it cannot go back to stock.")
                batch = MedicineBatch(
                    medicine_id=med.id, branch_id=branch_id, batch_number=line.batch_number.strip(),
                    expiry_date=line.expiry_date, quantity=0, loose_units=0, initial_quantity=0,
                    purchase_price=med.purchase_price or 0.0, status="active",
                )
            else:
                batch = (
                    db.query(MedicineBatch)
                    .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id, MedicineBatch.status == "active")
                    .order_by(MedicineBatch.expiry_date.desc())
                    .first()
                )
                if not batch:
                    raise ApiError(400, "return_batch_required", f"{med.name_en} has no batch here. Give a batch number and expiry date.")
            if batch.expiry_date and batch.expiry_date <= clock.today():
                raise ApiError(400, "batch_expired", f"Batch {batch.batch_number} of {med.name_en} is expired, choose another batch.")
            plan.append((med, batch, unit, line.quantity, price, tpb))

        for medicine_id, requested in requested_tablets.items():
            med = medicines_by_id[medicine_id]
            available = _recent_return_capacity_tablets(db, branch_id, medicine_id, tablets_per_box(med))
            if requested > available:
                raise ApiError(
                    400,
                    "return_quantity_exceeds_recent_sales",
                    f"{med.name_en}: this branch sold only {available} returnable tablets in the last {INVOICELESS_RETURN_LOOKBACK_DAYS} days.",
                )

        total = sum((money_round(p * q) for _, _, _, q, p, _ in plan), Decimal("0"))
        ret = SaleReturn(
            sale_id=None, branch_id=branch_id, user_id=current_user.id, refund_method=method,
            refund_amount=money_float(total), reason=(payload.reason or "")[:255],
        )
        db.add(ret)
        db.flush()
        for med, batch, unit, qty, price, tpb in plan:
            if batch.id is None:
                db.add(batch)
                db.flush()
            if unit == "tablet":
                restore_tablets(batch, qty, tpb)
            else:
                batch.quantity = (batch.quantity or 0) + qty
            if batch.status != "active":
                batch.status = "active"
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=None, medicine_id=med.id, batch_id=batch.id, unit=unit,
                                  unit_price=money_float(price), quantity=qty, amount=money_float(money_round(price * qty))))
            db.add(
                StockMovement(
                    medicine_id=med.id, batch_id=batch.id, branch_id=branch_id, movement_type="refund",
                    quantity_change=qty, unit_cost=med.purchase_price or 0.0, reference_type="RETURN",
                    reference_id=ret.id, reason=f"Return invoice RET-{ret.id:05d}", user_id=current_user.id,
                )
            )
        log_audit(
            db, "SALE_RETURN", "return", str(ret.id),
            f"Return invoice RET-{ret.id:05d}: {money_float(total):.2f} EGP back by {method}", user=current_user, severity="warning",
        )
        db.commit()
        db.refresh(ret)
        return _serialize_return(ret)


def list_returns(db: Session, current_user: User, sale_id: Optional[int], limit: int) -> list:
    q = db.query(SaleReturn).options(joinedload(SaleReturn.sale), joinedload(SaleReturn.user), joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine))
    if sale_id:
        q = q.filter(SaleReturn.sale_id == sale_id)
    if current_user.role != "admin" and current_user.branch_id:
        q = q.filter(SaleReturn.branch_id == current_user.branch_id)
    rows = q.order_by(SaleReturn.created_at.desc()).limit(limit).all()
    return [_serialize_return(r) for r in rows]
