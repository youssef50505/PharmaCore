"""Point of sale: creating a sale (FEFO allocation, discounts, loyalty, delivery), refunds, receipt and the sale JSON view."""

import logging
from datetime import datetime, time
from typing import Mapping, Optional, Sequence
from fastapi import Response
from sqlalchemy import func, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload
import json

from decimal import Decimal
from app.core import clock
from app.modules.platform import seed as seed_mod
from app.modules.pos.shift_lifecycle import ensure_drawer_session, open_shift_for
from app.core.database import WRITE_LOCK
from app.models import (
    Branch,
    ControlledDispensing,
    Customer,
    DeliveryEvent,
    DocumentIdentity,
    Driver,
    Medicine,
    MedicineBatch,
    Notification,
    Sale,
    SaleItem,
    SaleClaim,
    SalePayment,
    Shift,
    SaleReturn,
    StockMovement,
    User,
)
from app.core.permissions import can_see_cost, effective_roles, has_role, is_owner
from app.modules.pos.cart_tax import allocate_by_weight as _allocate_by_weight, cart_tax
from app.modules.pos.counter_refusals import enforce_discount_caps, refuse_over_credit_limit
from app.schemas import SaleCreate
from app.core.security import in_own_branch, log_audit
from app.shared.document_identity import (SALE_RECEIPT, freeze_identity, paper_identity, shop_blocks)
from app.shared.pack_cost import pack_refusal
from app.shared.services import (
    D,
    allocate_money,
    allocate_fefo_batches,
    allocate_fefo_tablets,
    atomic_deduct_batch,
    receipt_copy_line,
    receipt_refund_line,
    build_sale_receipt_pdf,
    count_ar,
    count_en,
    deduct_tablets,
    get_settings_dict,
    is_low_stock,
    money_float,
    money_for_column,
    money_round,
    next_sequence_number,
    restore_tablets,
    serialize_medicine,
    tablets_per_box,
    unit_size,
    movement_cost,
)
from app.core.errors import ApiError, clean_idempotency_key
from app.modules.platform.alerts import rule_enabled
from app.modules.eptts import service as eptts_service
from app.modules.pos import insurance_service, returns_service


SALE_PAYMENT_METHODS = ("cash", "card", "instapay", "wallet", "credit")


def _rate_text(value: Decimal) -> str:
    """A tax rate as a person reads it: 14, not 14.000, and 0, not 0E-1."""
    text = format(Decimal(value).normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def hide_cost(data: dict) -> dict:
    """Take the pharmacy's purchase cost and profit out of an invoice before a role that must not see them gets it."""
    data.pop("total_cost", None)
    data.pop("profit", None)
    for line in data.get("items", []):
        line.pop("unit_cost", None)
    return data


def refund_totals(db: Session, sale_ids: Sequence[int]) -> dict:
    """{sale id: (returns, money)} for these invoices: how many returns each carries and what they paid back.

    One grouped query for the whole page, not one per invoice: the history asks for up to 200 rows at a time and
    a per-row read would put a query behind every badge (#2393).
    """
    ids = [int(i) for i in sale_ids if i is not None]
    if not ids:
        return {}
    rows = (db.query(SaleReturn.sale_id, func.count(SaleReturn.id),
                     func.coalesce(func.sum(SaleReturn.refund_amount), 0.0))
            .filter(SaleReturn.sale_id.in_(ids))
            .group_by(SaleReturn.sale_id)
            .all())
    return {sale_id: (int(count), D(amount)) for sale_id, count, amount in rows}


def refund_view(items: Sequence[dict], returns: int, amount) -> dict:
    """What came back on this invoice, in the words the history row needs (#2393).

    `amount` is the money the returns posted - the sum of `sale_returns.refund_amount` - not the invoice total and
    not the payment: a full return can give back less than the customer handed over (his line's share of the bill,
    the part that cancelled debt, the insurer's part), and the row has to show the figure that actually left the
    drawer. Whether the invoice is *fully* back is read from the goods instead of the money: every line's tablets
    came back. Money would call an invoice with one cheap line still on the shelf "full".
    """
    if not returns:
        return {"state": "none", "count": 0, "amount": 0.0}
    line_tablets = sum(int(it.get("line_tablets") or 0) for it in items)
    back_tablets = sum(int(it.get("returned_tablets") or 0) for it in items)
    full = bool(line_tablets) and back_tablets >= line_tablets
    return {"state": "full" if full else "partial", "count": int(returns), "amount": money_float(D(amount))}


def receipt_identities(db: Session, sales: Sequence[Sale]) -> dict:
    """The shop identity each of these sales was issued under, read from the row frozen when the sale was written.

    A sale is a document, not a view: the number on the paper is the number the shop had when the invoice was issued,
    so changing the tax number in July leaves March's reprint saying March's number (#2245, #2429). One query for the
    identity rows and one read of the settings for the whole page, because the history screen asks for a page of
    sales and a query per row would cost a round trip each.

    A sale written before the identity table existed has no row. It prints the settings as they are now, which is the
    only identity left to print, and the block says `frozen: False` so the paper can say which identity it is showing.
    """
    return shop_blocks(db, SALE_RECEIPT, sales, get_settings_dict(db))


def sale_identity(db: Session, sale: Sale) -> dict:
    """The identity one sale's paper prints: the row frozen at issue, or today's settings for a sale that has none."""
    return receipt_identities(db, [sale])[sale.id]


def serialize_sale(sale: Sale, viewer: Optional[User] = None, returns_known: bool = True,
                   shop: Optional[dict] = None) -> dict:
    data = _serialize_sale_full(sale, returns_known=returns_known, shop=shop)
    return data if viewer is None or can_see_cost(viewer) else hide_cost(data)


def _line_unit_tablets(it) -> int:
    """Tablets in one selling unit of this line: a till needs it to offer boxes, strips and tablets."""
    med = getattr(it, "medicine", None)
    if med is None:
        return 1
    try:
        return unit_size(med, it.unit or "box")
    except ValueError:
        return max(1, tablets_per_box(med))


def _line_return_json(it, returns_known: bool = True) -> dict:
    """How much of this line came back, counted in tablets, and the unit sizes the return screen offers.

    Return rows are stored in the unit the customer handed back, so adding their quantities together would
    count two strips as two boxes. Everything here is in tablets; returned_quantity stays the line's own unit.
    """
    med = getattr(it, "medicine", None)
    size = _line_unit_tablets(it)
    returned = 0
    for r in (it.return_items if returns_known else []):
        unit = r.unit or (it.unit or "box")
        try:
            rsize = unit_size(med, unit) if med is not None else 1
        except ValueError:
            rsize = max(1, tablets_per_box(med)) if med is not None else 1
        returned += int(r.quantity) * rsize
    returned_amount = money_float(sum((D(r.amount or 0) for r in (it.return_items if returns_known else [])),
                                      Decimal("0")))
    return {
        "returned_amount": returned_amount,
        "returned_quantity": round(returned / size, 4) if size else 0,
        "returned_tablets": returned,
        "line_tablets": int(it.quantity) * size,
        "tablets_per_box": max(1, tablets_per_box(med)) if med is not None else 1,
        "tablets_per_strip": max(1, getattr(med, "tablets_per_strip", 1) or 1) if med is not None else 1,
    }


def _serialize_sale_full(sale: Sale, returns_known: bool = True, shop: Optional[dict] = None) -> dict:
    # the money that came back on this invoice: the whole total on a refunded sale, the sum of its returns otherwise
    returns = list(sale.returns) if returns_known else []
    refunded_total = (
        money_float(D(sale.total_amount)) if (sale.status or "") == "refunded"
        else money_float(sum((D(r.refund_amount or 0) for r in returns), Decimal("0")))
    )
    data = {
        "id": sale.id,
        "invoice_number": sale.invoice_number,
        "branch_id": sale.branch_id,
        "branch_name_en": sale.branch.name_en if sale.branch else "",
        "branch_name_ar": sale.branch.name_ar if sale.branch else "",
        # the identity the receipt prints: the row frozen in the transaction that wrote this sale (#2429)
        "shop": shop,
        "customer_id": sale.customer_id,
        "customer_name_en": sale.customer.name_en if sale.customer else "Walk-in Customer",
        "customer_name_ar": sale.customer.name_ar if sale.customer else "عميل نقدي",
        "cashier_id": sale.cashier_id,
        "session_id": sale.session_id,
        "cashier_name_en": sale.cashier.full_name_en if sale.cashier else "",
        "cashier_name_ar": sale.cashier.full_name_ar if sale.cashier else "",
        "subtotal": sale.subtotal,
        "discount_amount": sale.discount_amount,
        "tax_amount": sale.tax_amount,
        "total_amount": sale.total_amount,
        "total_cost": sale.total_cost,
        "profit": money_float(D(sale.total_amount) - D(sale.total_cost)),
        "amount_paid": sale.amount_paid,
        "change_amount": sale.change_amount,
        "payment_method": sale.payment_method,
        "payments": [{"method": p.method, "amount": money_float(D(p.amount))} for p in sale.payments],
        "wallet_fee": sale.wallet_fee or 0.0,
        "status": sale.status,
        "refund_debt_cancelled": sale.refund_debt_cancelled,
        # the drawer that paid a whole-invoice refund, and the money that came back either way (#1704): the row said
        # "refunded" and nothing else, so a shift close could not answer a refund that fell in another shift
        "refund_shift_id": sale.refund_shift_id,
        "refunded_total": refunded_total,
        "returns": [
            {"id": r.id, "refund_amount": money_float(D(r.refund_amount or 0)),
             "company_part": money_float(D(r.company_part or 0)),
             "debt_part": None if r.debt_part is None else money_float(D(r.debt_part or 0)),
             "refund_method": r.refund_method, "shift_id": r.shift_id,
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in returns
        ],
        # the drawer that paid a whole-invoice refund, and the money that came back either way (#1704): the row said
        # "refunded" and nothing else, so a shift close could not answer a refund that fell in another shift
        "refund_shift_id": sale.refund_shift_id,
        "refunded_total": refunded_total,
        "returns": [
            {"id": r.id, "refund_amount": money_float(D(r.refund_amount or 0)),
             "company_part": money_float(D(r.company_part or 0)),
             "debt_part": None if r.debt_part is None else money_float(D(r.debt_part or 0)),
             "refund_method": r.refund_method, "shift_id": r.shift_id,
             "created_at": r.created_at.isoformat() if r.created_at else None}
            for r in returns
        ],
        "loyalty_points_earned": sale.loyalty_points_earned,
        "loyalty_points_redeemed": sale.loyalty_points_redeemed,
        "notes": sale.notes,
        "order_type": sale.order_type or "pickup",
        "driver_id": sale.driver_id,
        "driver_name": sale.driver_name or "",
        "controlled_dispensing": [
            {"medicine_id": d.medicine_id, "prescription_no": d.prescription_no, "patient_name": d.patient_name,
             "patient_national_id": d.patient_national_id, "prescriber_name": d.prescriber_name,
             "prescriber_license": d.prescriber_license or ""}
            for d in sale.controlled_dispensing
        ],
        "insurance": insurance_service.sale_view(sale.claim),
        "delivery_status": sale.delivery_status or "",
        "delivered_at": sale.delivered_at.isoformat() if sale.delivered_at else None,
        "delivery_collected": sale.delivery_collected or 0.0,
        "cash_at_door": bool(sale.cash_at_door),
        "customer_code": str(sale.customer_id) if sale.customer_id else "",
        "customer_name": sale.customer_name or (((sale.customer.name_en or sale.customer.name_ar) if sale.customer else "")),
        "customer_phone": sale.customer_phone or (sale.customer.phone if sale.customer else ""),
        "customer_address": sale.customer_address or (sale.customer.address if sale.customer else "") or "",
        "created_at": sale.created_at.isoformat(),
        "items": [
            {
                "id": it.id,
                "medicine_id": it.medicine_id,
                "medicine_name_en": it.medicine_name_en,
                "medicine_name_ar": it.medicine_name_ar,
                "batch_number": it.batch_number,
                "quantity": it.quantity,
                "unit": it.unit or "box",
                # what the customer bought, in the unit it was rung (NULL on lines sold before it was recorded), so a
                # receipt on screen can print "1 strip (12 tablets)" instead of the 12 tablets the line is stored as
                "sold_unit": it.sold_unit,
                "sold_quantity": float(it.sold_quantity) if it.sold_quantity is not None else None,
                "sold_unit_price": it.sold_unit_price,
                "unit_price": it.unit_price,
                "unit_cost": it.unit_cost,
                "discount_amount": it.discount_amount,
                "line_total": it.line_total,
                **_line_return_json(it, returns_known),
            }
            for it in sale.items
        ],
    }
    return data


def _sale_by_idempotency_key(db: Session, idem_key: str) -> Optional[Sale]:
    return (
        db.query(Sale)
        .options(joinedload(Sale.items), joinedload(Sale.branch), joinedload(Sale.customer), joinedload(Sale.cashier))
        .filter(Sale.idempotency_key == idem_key)
        .first()
    )


def _line_in_tablets(unit: str, quantity: int, tpb: int, tps: int) -> int:
    """A cart line in the unit the sale stores it: boxes and strips become tablets, a tablet line is already there.

    A split line is kept as tablets (one ledger rule), so the replay check has to read the cart the till sent in that
    same unit: a strip line and the tablet rows it became are one cart, not two."""
    unit = (unit or "box").lower()
    if unit == "box":
        return int(quantity) * max(1, tpb)
    if unit == "strip":
        return int(quantity) * max(1, tps)
    return int(quantity)


def _refuse_expired_only_stock(db: Session, med: Medicine, branch_id: int, need_tablets: int, have_tablets: int) -> None:
    """Refuse an expired lot for being expired, not for being missing.

    When the only stock of the medicine that could have covered the line is on the shelf but has expired, "not enough
    stock" is the one thing about the shelf that is not true: it sends the cashier looking for a delivery that never
    arrived instead of pulling the lot. The refusal itself is the same - this only names the reason, and it says
    nothing when the shelf really is short, because there the generic sentence is the honest one.

    Recalled, disposed and returned stock is left alone: those are refused as not sellable today, and the issue this
    closes is the expired lot."""
    tpb = max(1, tablets_per_box(med))
    today = clock.today()
    expired = [
        b for b in db.query(MedicineBatch)
        .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id)
        .all()
        if b.status in ("active", "expired") and b.expiry_date <= today
        and ((b.quantity or 0) > 0 or (b.loose_units or 0) > 0)
    ]
    if not expired:
        return
    expired_tablets = sum((b.quantity or 0) * tpb + (b.loose_units or 0) for b in expired)
    if have_tablets + expired_tablets < need_tablets:
        return  # even counting it the line is short: there the generic sentence is the true one
    # the earliest one: the lot that would have gone out first, and the one to pull off the shelf
    b = min(expired, key=lambda x: (x.expiry_date, x.id))
    what = (f"the {b.quantity} boxes of lot {b.batch_number}" if (b.quantity or 0) > 0
            else f"the loose tablets of lot {b.batch_number}")
    rest = "there is no other stock." if have_tablets <= 0 else "there is sellable stock on another lot."
    raise ApiError(400, "batch_expired", f"{med.name_en}: {what} expired on {b.expiry_date.strftime('%d/%m/%Y')}; {rest}")


def _cart_of_request(db: Session, payload: SaleCreate) -> tuple:
    ids = {i.medicine_id for i in payload.items}
    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(ids)).all()} if ids else {}
    lines = []
    for i in payload.items:
        med = meds.get(i.medicine_id)
        lines.append((i.medicine_id, _line_in_tablets(
            i.unit, i.quantity,
            tablets_per_box(med) if med is not None else 1,
            int(med.tablets_per_strip or 1) if med is not None else 1)))
    return (tuple(sorted(lines)), payload.customer_id, (payload.order_type or "pickup").lower())


def _cart_of_sale(sale: Sale) -> tuple:
    lines = []
    for i in sale.items:
        if (i.unit or "box").lower() == "box":
            # a box row counts boxes; the pack it was sold under is on the row itself
            lines.append((i.medicine_id, int(i.quantity) * max(1, int(i.tablets_per_box or 1))))
        else:
            lines.append((i.medicine_id, int(i.quantity)))  # a split row is already in tablets
    return (tuple(sorted(lines)), sale.customer_id, (sale.order_type or "pickup").lower())


def _replay_sale(db: Session, existing: Sale, payload: SaleCreate, current_user: User,
                 response: Optional[Response] = None) -> dict:
    """A retry gets the saved sale back, but only for the same person, branch and cart.

    A key reused by someone else, or with a different cart, is an error rather than a silent replay: the cashier
    would otherwise ring up a new basket and be handed the old invoice, and the new items would leave unpaid.

    The answer carries `Idempotent-Replayed` when the caller passed a response, the same header the middleware sets
    on a header-keyed retry. `Sale.idempotency_key` is the till's older way of naming a retry and it travels in the
    body, so the middleware never sees it; without the header the cashier cannot tell a replay from a new sale and
    one press becomes two printed receipts. The body key stays accepted for older tills."""
    if existing.cashier_id != current_user.id or existing.branch_id != payload.branch_id:
        raise ApiError(422, "idempotency_key_reused", "This Idempotency-Key was already used for a different request.")
    if _cart_of_sale(existing) != _cart_of_request(db, payload):
        raise ApiError(422, "idempotency_key_reused", "This Idempotency-Key was already used for a different cart.")
    if response is not None:
        response.headers["Idempotent-Replayed"] = "true"
    return serialize_sale(existing, current_user, shop=sale_identity(db, existing))


def _line_gross(allocs, med, pricing_policy: str) -> Decimal:
    """The exact gross the server will post for an allocation: per batch, its own price under batch_price."""
    line_gross = Decimal("0")
    for batch, take_qty in allocs:
        unit_sell = D(batch.selling_price) if (pricing_policy == "batch_price" and batch.selling_price is not None) else D(med.selling_price)
        line_gross += money_round(unit_sell * D(take_qty))
    return line_gross


# the refusal lives in one place now, shared with every other path that moves stock in a unit (#2567)
_pack_refusal = pack_refusal


def preview_line_price(db: Session, current_user: User, medicine_id: int, branch_id: int, quantity: int, unit: str = "box") -> dict:
    """The unit price the server will charge for this exact quantity, under the shop's pricing policy.

    Read-only: same allocation (FEFO) and same rounding as create_sale, so a till that shows this number
    bills what the customer agreed to and the sale posts without a price_changed refusal.
    """
    if quantity is None or quantity <= 0:
        raise ApiError(400, "quantity_invalid", "Quantity must be greater than zero.")
    med = db.query(Medicine).filter(Medicine.id == medicine_id, Medicine.is_active == True).first()
    if not med:
        raise ApiError(404, "medicine_not_found", f"Medicine #{medicine_id} not found.")
    pricing_policy = get_settings_dict(db).get("pricing_policy", "default_price")
    unit = (unit or "box").lower()
    try:
        if unit == "box":
            allocs = allocate_fefo_batches(db, med.id, branch_id, quantity)
            gross = _line_gross(allocs, med, pricing_policy)
        else:
            usize = unit_size(med, unit)
            allocate_fefo_tablets(db, med, branch_id, quantity * usize)
            price_per_unit = money_round(D(med.selling_price) * D(usize) / D(tablets_per_box(med)))
            gross = money_round(price_per_unit * D(quantity))
    except ValueError as exc:
        raise ApiError(400, "quantity_invalid", _pack_refusal(med, exc))
    return {
        "medicine_id": med.id,
        "branch_id": branch_id,
        "unit": unit,
        "quantity": quantity,
        "pricing_policy": pricing_policy,
        "unit_price": money_float(money_round(gross / D(quantity))),
        "line_total": money_float(gross),
    }


def _store_line_tax(rows: list, line_tax, treatment: str, reason: str, shop_rate: Decimal) -> None:
    """A cart line's tax onto the rows it was split into: the rows add up to the line's tax, and a row with no taxable
    amount gets nothing."""
    nets = [money_round(D(r.line_total)) for r in rows]
    shares = _allocate_by_weight(money_round(D(line_tax)), nets)
    rate = shop_rate if treatment == "shop" else Decimal("0")
    for row, share in zip(rows, shares):
        row.tax_treatment = treatment
        row.tax_reason_code = reason
        row.tax_rate_pct = rate
        row.tax_amount = money_float(share)


def create_sale(payload: SaleCreate, idempotency_key_header: Optional[str], db: Session, current_user: User,
                response: Optional[Response] = None):
    if not payload.items:
        raise ApiError(400, "sale_cart_empty", "Cart cannot be empty.")
    if payload.payment_method not in SALE_PAYMENT_METHODS:
        raise ApiError(400, "payment_method_invalid", "Payment method must be cash, card, instapay, wallet or credit.")
    split_legs = None
    if payload.payments:
        for leg in payload.payments:
            if leg.method not in ("cash", "card", "instapay", "wallet"):
                # credit debt stays a standalone payment method so partial-credit rules keep working
                raise ApiError(400, "payment_method_invalid", "Split payment methods must be cash, card, instapay or wallet.")
        split_legs = [(leg.method, money_round(D(leg.amount))) for leg in payload.payments]
    collect_at_door = bool(getattr(payload, "collect_at_door", False))
    if collect_at_door:
        # the owner's rule: a delivery order's cash is collected by the driver at the door, never at the till
        if (payload.order_type or "").lower() != "delivery":
                        raise ApiError(
                400,
                "collect_at_door_not_delivery",
                "تحصيل الكاش عند الباب للطلبات اللي نوعها توصيل بس: شيل الخيار ده أو غيّر نوع الطلب لتوصيل. "
                "(Cash collected at the door only applies to a delivery order.)"
            )
        if payload.payment_method != "cash" or payload.payments:
                        raise ApiError(
                400,
                "collect_at_door_needs_cash",
                "طلب التوصيل اللي بيتحصّل عند الباب كاش بس: اختار كاش وشيل الدفعات المقسّمة. "
                "(A delivery order paid at the door is cash only; send no payment legs.)"
            )
    if collect_at_door and payload.insurance_policy_id:
        # the door ledger model assumes the driver holds the full total; an insurer's share is never in his hands
                raise ApiError(
            400,
            "insurance_not_at_door",
            "الفاتورة اللي على شركة تأمين ما ينفعش تتحصّل عند الباب: شيل التأمين أو حصّل في الكاشير. "
            "(An insured sale cannot be collected at the door.)"
        )
    if payload.payment_method == "credit" and not payload.customer_id:
        # an unpaid credit sale is booked as the customer's debt; with no customer the money is simply lost
        raise ApiError(400, "credit_needs_customer", "A credit sale needs a registered customer.")

    if not in_own_branch(current_user, payload.branch_id):
        raise ApiError(403, "branch_forbidden", "The user may only sell in their own branch.")

    idem_key = clean_idempotency_key(idempotency_key_header, payload.idempotency_key)

    with WRITE_LOCK:
        # Idempotency check (safe retry after network drop)
        if idem_key:
            existing_sale = _sale_by_idempotency_key(db, idem_key)
            if existing_sale:
                return _replay_sale(db, existing_sale, payload, current_user, response)

        branch = db.query(Branch).filter(Branch.id == payload.branch_id, Branch.is_active == True).first()
        if not branch:
            raise ApiError(400, "branch_invalid", "Invalid or inactive branch.")

        # Serialize against shift close: a sale must belong to an open drawer lifecycle.
        # PostgreSQL locks the open shift row; SQLite's process-wide WRITE_LOCK protects the
        # single-process desktop deployment. A branch with several drawers gives the one this cashier works in.
        open_shift = open_shift_for(db, payload.branch_id, current_user, lock=True)
        # the sale carries the session that was counting at the counter, opened here at the first sale if the cashier
        # has none (a token without `sid`, or a cashier who is not a member of the shift) - never a refusal
        sale_session_id = ensure_drawer_session(db, open_shift, current_user)

        settings = get_settings_dict(db)
        pricing_policy = settings.get("pricing_policy", "default_price")
        # The shop's tax rate is the owner's setting. A till (or a forged request) cannot pick its own rate: a rate
        # it states must be the shop's rate, and leaving the field out means the shop's rate.
        try:
            shop_tax = D(settings.get("tax_rate", "0") or "0")
        except Exception:
            shop_tax = Decimal("0")
        # A rate the till states has to be the shop's rate; a rate it leaves out means "charge the shop's rate".
        # What may not happen is a sale charged at a rate the shop does not have (#2210). "Left out" and "zero" stay
        # two different facts: a shop with no rate records the line with no rate at all, and a stated zero records a
        # line priced at zero (#2281).
        sent_tax = None if payload.tax_rate is None else D(payload.tax_rate)
        # A desktop build that shipped before the rate was carried (v2.0.10, tag 4b40d05d) sends `tax_rate: 0` on every
        # sale as a placeholder - it is not a statement that the sale is untaxed. A shop that charges a rate would
        # refuse every sale from that till. The desktop does auto-update (`desktop/src/updater/*`, electron-updater),
        # but this branch stays so an installed terminal that has not yet taken an update can still sell. The rule
        # that changes is not "zero is accepted": it is that a zero from a client that does not know the rate is not a
        # zero-rate declaration, so it is read as "left out" and the line says so.
        legacy_zero_tax = sent_tax is not None and sent_tax == 0 and shop_tax > 0
        if legacy_zero_tax:
            sent_tax = None
        if sent_tax is None:
            tax_rate_pct = shop_tax if shop_tax > 0 else None
        elif shop_tax > 0 and sent_tax != shop_tax:
            # A rated shop is charged its own rate by everyone: the rate is the shop's setting, and a sale that needs a
            # different one is a named document type that sets the treatment, not a number on the line.
            raise ApiError(
                422, "tax_rate_missing",
                f"The shop charges {_rate_text(shop_tax)}% and this sale states {_rate_text(sent_tax)}%. "
                f"Leave the rate out to charge the shop's {_rate_text(shop_tax)}%.",
                detail_ar=f"المحل بيحسب ضريبة {_rate_text(shop_tax)}% والفاتورة جاية بنسبة {_rate_text(sent_tax)}%. "
                          "سيب النسبة فاضية عشان تتحسب نسبة المحل.",
            )
        elif sent_tax != shop_tax and not is_owner(current_user):
            # A shop with no rate has to be given one by someone, and that is the owner's call, not the till's.
            raise ApiError(403, "tax_rate_forbidden", "Only the owner can charge a tax rate different from the shop setting.")
        else:
            tax_rate_pct = sent_tax
        charge_rate = tax_rate_pct if tax_rate_pct is not None else Decimal("0")

        gross_subtotal = Decimal("0")
        total_item_discounts = Decimal("0")
        net_subtotal = Decimal("0")
        total_cost = Decimal("0")
        prepared_allocations = []

        # A medicine may appear once per unit (e.g. boxes and strips together). Stock is checked pooled, in tablets.
        seen_pairs = set()
        need_tablets: dict = {}
        for item in payload.items:
            pair = (item.medicine_id, (item.unit or "box").lower())
            if pair in seen_pairs:
                raise ApiError(400, "sale_duplicate_line", "Each medicine can appear once per unit on the invoice. Add the quantities together.")
            seen_pairs.add(pair)
        active_meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_({i.medicine_id for i in payload.items}), Medicine.is_active == True).all()}
        for item in payload.items:
            med_chk = active_meds.get(item.medicine_id)
            if not med_chk:
                raise ApiError(404, "medicine_not_found", f"Medicine #{item.medicine_id} not found.")
            u_chk = (item.unit or "box").lower()
            try:
                size_chk = tablets_per_box(med_chk) if u_chk == "box" else unit_size(med_chk, u_chk)
            except ValueError as exc:
                raise ApiError(400, "quantity_invalid", _pack_refusal(med_chk, exc))
            need_tablets[med_chk.id] = need_tablets.get(med_chk.id, 0) + item.quantity * size_chk
        for mid_chk, need_chk in need_tablets.items():
            med_chk = active_meds[mid_chk]
            have_chk = serialize_medicine(med_chk, payload.branch_id)["available_tablets"]
            if need_chk > have_chk:
                # stock that is on the shelf but cannot be sold is a different refusal from stock that is not there
                _refuse_expired_only_stock(db, med_chk, payload.branch_id, need_chk, have_chk)
                # The sentence names the medicine and the count, and it is the sentence the cashier must see: the
                # inventory table's line for this code says only that a batch is short, and overwriting it left the
                # till reading the stock screen's wording with no name and no number (#1493). The Arabic comes from
                # the code dictionary, which carries the two numbers through its own pattern.
                raise ApiError(400, "stock_insufficient", f"{med_chk.name_en}: only {have_chk} tablets in stock for this invoice (boxes + strips + tablets together).")

        # controlled medicines (narcotic/psychotropic) may not leave the till without the prescription they came with
        capture = payload.controlled_dispensing or {}
        controlled_meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(need_tablets), Medicine.controlled_class != "").all()}
        missing = [(controlled_meds[mid].name_en or controlled_meds[mid].name_ar) for mid in controlled_meds if mid not in capture]
        if missing:
            raise ApiError(400, "controlled_prescription_required", "Prescription required for: " + ", ".join(missing))
        sale_med_ids = {item.medicine_id for item in payload.items}
        for mid in capture:
            if mid not in sale_med_ids:
                raise ApiError(400, "medicine_not_in_sale", "This medicine is not on that sale.")
            if mid not in controlled_meds:
                raise ApiError(400, "medicine_not_controlled", "This medicine is not marked as a controlled drug.")
        # Lock medicines in a canonical order (medicine_id, then unit): FEFO allocation takes a row lock on
        # every batch of each medicine it touches, and on the LAN server several workers run sales for one
        # branch in parallel. Two invoices listing the same medicines in different line orders would lock
        # the same batch rows in opposite order and deadlock on PostgreSQL. Invoice lines keep the payload
        # order; only the locking order is canonical.
        prepared: dict = {}
        alloc_order = sorted(range(len(payload.items)),
                             key=lambda i: (payload.items[i].medicine_id, (payload.items[i].unit or "box").lower()))
        for idx in alloc_order:
            item = payload.items[idx]
            med = active_meds.get(item.medicine_id)
            if not med:
                raise ApiError(404, "medicine_not_found", f"Medicine #{item.medicine_id} not found.")
            unit = (item.unit or "box").lower()
            if unit == "box":
                try:
                    allocs = allocate_fefo_batches(db, med.id, payload.branch_id, item.quantity)
                except ValueError as exc:
                    raise ApiError(400, "quantity_invalid", _pack_refusal(med, exc))
                # Exact line gross respecting pricing policy (batch_price vs default_price)
                line_gross = _line_gross(allocs, med, pricing_policy)
            else:
                try:
                    usize = unit_size(med, unit)
                    allocs = allocate_fefo_tablets(db, med, payload.branch_id, item.quantity * usize)
                except ValueError as exc:
                    raise ApiError(400, "quantity_invalid", _pack_refusal(med, exc))
                price_per_unit = money_round(D(med.selling_price) * D(usize) / D(tablets_per_box(med)))
                line_gross = money_round(price_per_unit * D(item.quantity))

            # the till sent the price it showed: if the catalogue moved under the cart, refuse instead of
            # billing a price the cashier never quoted (a wrong bill the customer did not agree to)
            if getattr(item, "unit_price", None) is not None and item.quantity:
                charged = money_round(line_gross / D(item.quantity))
                if abs(D(item.unit_price) - charged) > Decimal("0.01"):
                    raise ApiError(
                        409,
                        "price_changed",
                        f"{med.name_en}: السعر اتغير من {money_float(D(item.unit_price)):.2f} لـ {money_float(charged):.2f} جنيه"
                        f"{' (سعر التشغيلة اللي هتتصرف)' if pricing_policy == 'batch_price' else ''}. "
                        f"امسح السطر وضيفه تاني بالسعر الجديد. "
                        f"(The price changed from {money_float(D(item.unit_price)):.2f} to {money_float(charged):.2f} EGP"
                        f"{' - the batch price, which is what this shop charges' if pricing_policy == 'batch_price' else ''}. "
                        f"Remove the line and add it again at the new price.)",
                    )

            item_disc = money_round(D(item.discount_amount))
            if item_disc > line_gross:
                raise ApiError(400, "discount_exceeds_line", f"Item discount on {med.name_en} cannot exceed line subtotal.")

            gross_subtotal += line_gross
            total_item_discounts += item_disc
            net_subtotal += (line_gross - item_disc)
            prepared[idx] = (med, item, allocs, item_disc, unit, line_gross)
        prepared_allocations = [prepared[i] for i in range(len(payload.items))]

        loyalty_discount = Decimal("0")
        customer = None
        if payload.customer_id:
            # row lock + fresh read: loyalty_points/debt_balance are written as absolute values below, and a
            # concurrent debt payment locks this row too - an unlocked or session-cached read loses its update
            customer = db.query(Customer).filter(Customer.id == payload.customer_id).with_for_update().populate_existing().first()
            if not customer:
                raise ApiError(404, "customer_not_found", "Selected customer not found.")
            if payload.redeem_loyalty_points > 0:
                if payload.redeem_loyalty_points > customer.loyalty_points:
                    raise ApiError(400, "loyalty_insufficient", "Insufficient customer loyalty points.")
                loyalty_discount = money_round(D(payload.redeem_loyalty_points) * Decimal("0.5"))

        invoice_disc = money_round(D(payload.discount_amount))
        combined_manual_discount = total_item_discounts + invoice_disc
        enforce_discount_caps(current_user, gross_subtotal, combined_manual_discount, loyalty_discount)

        total_invoice_discount = invoice_disc + loyalty_discount
        if total_invoice_discount > net_subtotal:
            total_invoice_discount = net_subtotal

        # Per-line VAT (#1683), from the one rule the parked-cart estimate prices with too (#2208): the invoice
        # discount is spread over the lines before tax so each line's tax stands on its own, and a line whose
        # treatment is not "shop" carries none of the rate.
        line_nets = [max(Decimal("0"), money_round(line_gross - item_disc))
                     for _m, _i, _a, item_disc, _u, line_gross in prepared_allocations]
        treatments = [((getattr(med, "tax_treatment", None) or "shop")) for med, *_ in prepared_allocations]
        reasons = [((getattr(med, "tax_reason_code", None) or "shop_default")) for med, *_ in prepared_allocations]
        taxable, tax_amount, line_taxes = cart_tax(line_nets, treatments, total_invoice_discount, charge_rate)
        total_amount = money_round(taxable + tax_amount)
        claim_plan = None
        if payload.insurance_policy_id:
            if payload.payment_method == "credit":
                                raise ApiError(
                    400,
                    "insurance_credit_unsupported",
                    "الفاتورة اللي على شركة تأمين ما ينفعش تكون آجلة: اختار طريقة دفع تانية أو شيل التأمين. "
                    "(An insured sale cannot also be a credit sale.)"
                )
            claim_plan = insurance_service.plan_claim(db, customer.id if customer else None, payload.insurance_policy_id, total_amount)
            # the customer's own tender(s) stay as sent; the company's share is one more leg, so drawer cash counts only what was handed over
            own_legs = split_legs if split_legs is not None else [(payload.payment_method, money_round(D(payload.amount_paid)))]
            split_legs = [leg for leg in own_legs if leg[1] > 0]
            if claim_plan["company_share"] > 0:
                split_legs.append(("insurance", claim_plan["company_share"]))
        if split_legs is not None:
            paid_dec = money_round(sum((amt for _, amt in split_legs), Decimal("0")))
            wallet_present = any(m == "wallet" for m, _ in split_legs)
        else:
            paid_dec = money_round(D(payload.amount_paid))
            wallet_present = payload.payment_method == "wallet"

        # Vodafone/Orange Cash: the customer pays a fee on top (default 1%, setting wallet_fee_pct), shown as its own line.
        # The fee is on what the wallet rail settles of the bill, never on the whole invoice: a split sale whose
        # wallet leg covers 100 of a 272 bill charges 1.00, not 2.72 (an exact split tender is then also enough).
        wallet_fee = Decimal("0")
        if wallet_present:
            try:
                fee_pct = Decimal(str(settings.get("wallet_fee_pct", "1") or "0"))
            except Exception:
                fee_pct = Decimal("1")
            insurer_share = claim_plan["company_share"] if claim_plan else Decimal("0")
            if split_legs is not None:
                wallet_legs = sum((amt for m, amt in split_legs if m == "wallet"), Decimal("0"))
                other_own = sum((amt for m, amt in split_legs if m not in ("wallet", "insurance")), Decimal("0"))
                fee_base = min(wallet_legs, max(Decimal("0"), (total_amount - insurer_share) - other_own))
            else:
                fee_base = total_amount - insurer_share
            wallet_fee = money_round(fee_base * fee_pct / Decimal("100"))
        amount_due = total_amount + wallet_fee
        if collect_at_door:
            # nothing is handed over at the till: the driver brings the bill back when he delivers
            paid_dec = Decimal("0")
            wallet_fee = Decimal("0")
            amount_due = total_amount

        # opt-in per-customer credit limit (NULL = unlimited): the unpaid part of a credit sale must not
        # push the customer's debt over it. Runs inside WRITE_LOCK, so the debt read is serialized.
        if payload.payment_method == "credit":
            refuse_over_credit_limit(customer, total_amount - paid_dec)

        # split tenders must cover the bill in full; only a standalone credit sale may be paid in part
        if not collect_at_door and (split_legs is not None or payload.payment_method != "credit") and paid_dec < amount_due:
            raise ApiError(400, "payment_insufficient", "Amount paid is less than total amount.")

        # Only cash can be handed back as change. A card, wallet or instapay leg above the bill takes more than the
        # bill on a rail that cannot give change at the counter - 100.00 by card on a 68.00 invoice posts a 100.00 card
        # row and would owe the customer 32.00 back - and that difference can only be returned through a separate
        # refund path the till cannot represent in the same transaction. So those legs are covered by what is owed,
        # and cash keeps the right to overpay.
        if not collect_at_door:
            legs = split_legs if split_legs is not None else [(payload.payment_method, paid_dec)]
            # a standalone credit sale's amount_paid is a cash down payment at the till (it is read back as
            # credit_down_payment and earns loyalty as money paid), not a card tender, so the overpay rule must not
            # fire on it: refusing a down payment under a message about card, wallet and instapay would tell the
            # cashier something false about the money in their own drawer
            non_cash = money_round(sum((amt for m, amt in legs if m not in ("cash", "credit")), Decimal("0")))
            if non_cash > amount_due:
                raise ApiError(
                    400,
                    "payment_overpay_not_cash",
                    f"مينفعش الكارت أو المحفظة أو الإنستاباي يدفعوا أكتر من الفاتورة: المدفوع بيهم {money_float(non_cash):.2f} ج.م"
                    f" والفاتورة {money_float(amount_due):.2f} ج.م. الكاش بس هو اللي بيرجع منه باقي، فخلي المبلغ غير النقدي"
                    f" {money_float(amount_due):.2f} ج.م أو أقل والباقي ادفعه كاش. "
                    f"(Card, wallet and instapay cannot be paid above the bill: {money_float(non_cash):.2f} EGP against"
                    f" {money_float(amount_due):.2f} EGP. Only cash can overpay and take change.)",
                )

        # the legacy payment_method stays meaningful for old reports: the largest leg of a split
        eff_method = payload.payment_method if split_legs is None else max(split_legs, key=lambda leg: leg[1])[0]
        if claim_plan:  # a return refunds the customer the way they paid, never to the insurer
            own = [leg for leg in split_legs if leg[0] != "insurance"]
            eff_method = max(own, key=lambda leg: leg[1])[0] if own else "insurance"

        change_amount = max(Decimal("0"), money_round(paid_dec - amount_due))

        start_at = 0 if (not seed_mod._demo_enabled() and db.query(Sale.id).first() is None) else 1060
        seq_val = next_sequence_number(db, "invoice", start_at=start_at)
        invoice_number = f"INV-{clock.today().year}-{seq_val:04d}"

        order_type = "delivery" if (payload.order_type or "").lower() == "delivery" else "pickup"
        driver = None
        eff_address = (payload.customer_address.strip() or (customer.address if customer else "") or "").strip()
        if order_type == "delivery":
            if not payload.driver_id:
                raise ApiError(400, "delivery_driver_required", "اختر سائق التوصيل.")
            driver = db.query(Driver).filter(Driver.id == payload.driver_id, Driver.is_active == True).first()
            if not driver:
                raise ApiError(400, "delivery_driver_invalid", "السائق غير موجود أو غير نشط.")
            if not eff_address:
                raise ApiError(400, "delivery_address_required", "العنوان مطلوب للتوصيل.")
        sale = Sale(
            invoice_number=invoice_number,
            idempotency_key=idem_key,
            wallet_fee=money_for_column(Sale.wallet_fee, wallet_fee),
            branch_id=payload.branch_id,
            shift_id=open_shift.id,
            session_id=sale_session_id,
            customer_id=customer.id if customer else None,
            cashier_id=current_user.id,
            # the paper and the books say what the customer was charged and what they were let off: the subtotal is
            # the gross of the lines, so the receipt's discount row has something to add up to, and every discount
            # stays in the column it belongs to - the line's own on `SaleItem.discount_amount`, the invoice's on
            # `Sale.discount_amount` - and whoever wants the total of them adds the two up explicitly. Net was the
            # subtotal and a line discount was nobody's figure: the till discounts per line, so the shop's own reports
            # counted none of it and the receipt printed a net subtotal with no discount row (#2088)
            subtotal=money_for_column(Sale.subtotal, gross_subtotal),
            discount_amount=money_for_column(Sale.discount_amount, total_invoice_discount),
            tax_amount=money_for_column(Sale.tax_amount, tax_amount),
            total_amount=money_for_column(Sale.total_amount, total_amount),
            total_cost=0.0,
            amount_paid=money_for_column(Sale.amount_paid, paid_dec),
            change_amount=money_for_column(Sale.change_amount, change_amount),
            payment_method=eff_method,
            status="completed",
            # one point per 20 EGP actually paid: a credit sale earns on what was paid so far, not on the debt
            loyalty_points_earned=int((min(paid_dec, total_amount) if eff_method == "credit" else total_amount) // Decimal("20")) if customer and not collect_at_door else 0,
            loyalty_points_redeemed=payload.redeem_loyalty_points if customer else 0,
            notes=payload.notes,
            customer_name=((customer.name_en or customer.name_ar) if customer else payload.customer_name.strip())[:140],
            customer_phone=((customer.phone or "") if customer else payload.customer_phone.strip())[:40],
            customer_address=(payload.customer_address.strip() or (customer.address if customer else "") or "")[:255],
            order_type=order_type,
            driver_id=driver.id if driver else None,
            driver_name=(driver.name if driver else "")[:140],
            delivery_status="assigned" if order_type == "delivery" else "",
            cash_at_door=collect_at_door,
        )
        if customer and payload.customer_address.strip() and payload.customer_address.strip() != (customer.address or ""):
            customer.address = payload.customer_address.strip()[:255]
        db.add(sale)
        try:
            db.flush()
        except IntegrityError:
            # two workers with the same key (PostgreSQL, several processes): the unique key let one through, the other replays it
            db.rollback()
            saved = _sale_by_idempotency_key(db, idem_key) if idem_key else None
            if saved is None:
                raise
            return _replay_sale(db, saved, payload, current_user, response)

        # The identity this sale's paper carries, frozen in the transaction that issues it (#2245): the branch address
        # and the ETA fields resolved as they are now, so a reprint after a rename or a tax-number change prints the
        # company the customer was handed rather than today's settings.
        freeze_identity(db, SALE_RECEIPT, sale.id, settings, branch)

        # one payment row per tender leg; a single-tender sale still writes its one row so reads are uniform
        if split_legs is not None:
            for leg_method, leg_amount in split_legs:
                db.add(SalePayment(sale_id=sale.id, method=leg_method, amount=money_float(leg_amount)))
        else:
            # a pay-at-the-door order records the tender the driver will collect, so the delivery knows what to bring back
            db.add(SalePayment(sale_id=sale.id, method=payload.payment_method, amount=money_float(amount_due if collect_at_door else paid_dec)))

        # the prescription capture rides the same transaction as the sale, so a blocked sale keeps no half-state
        for mid, entry in capture.items():
            db.add(ControlledDispensing(
                sale_id=sale.id, medicine_id=mid, prescription_no=entry.prescription_no.strip(),
                patient_name=entry.patient_name.strip(), patient_national_id=entry.patient_national_id,
                prescriber_name=entry.prescriber_name.strip(), prescriber_license=entry.prescriber_license.strip(),
                created_by=current_user.id,
            ))
            log_audit(db, "CONTROLLED_DISPENSED", "sale", str(sale.id),
                      f"{controlled_meds[mid].name_en} ({controlled_meds[mid].controlled_class}) prescription {entry.prescription_no.strip()}",
                      user=current_user, severity="warning")

        if claim_plan:
            db.flush()
            insurance_service.record_claim(db, sale, claim_plan)

        # a delivery order starts its lifecycle assigned to the driver chosen at the register
        if order_type == "delivery" and driver is not None:
            db.add(DeliveryEvent(sale_id=sale.id, event="assigned", actor_id=current_user.id, driver_id=driver.id))

        for line_idx, (med, item_in, allocs, item_disc, unit, line_gross) in enumerate(prepared_allocations):
            if unit != "box":
                tpb = tablets_per_box(med)
                unit_tabs = unit_size(med, unit)  # tablets in one strip, or 1 for a tablet
                unit_sell = money_round(D(med.selling_price) * D(unit_tabs) / D(tpb))  # the price of one strip/tablet
                total_tabs = sum(t for _, t in allocs)
                line_net = line_gross - item_disc
                per_tab_sell = D(med.selling_price) / D(tpb)
                done_total = Decimal("0")
                done_disc = Decimal("0")
                line_rows = []
                for i, (batch, take_tabs) in enumerate(allocs):
                    try:
                        deduct_tablets(batch, take_tabs, tpb, db=db)
                    except ValueError as exc:
                        db.rollback()
                        logging.getLogger("pharmacore").warning("sale stock conflict: %s", exc, exc_info=True)
                        raise ApiError(409, "stock_conflict",
                                       "Another sale took this stock at the same moment. Check the quantity and try again.")
                    box_cost = D(batch.purchase_price if batch.purchase_price is not None else med.purchase_price)
                    unit_cost = box_cost / D(tpb)
                    total_cost += money_round(unit_cost * D(take_tabs))
                    if i == len(allocs) - 1:
                        portion_disc = item_disc - done_disc
                        portion_total = line_net - done_total
                    else:
                        portion_disc = money_round(item_disc * D(take_tabs) / D(total_tabs))
                        portion_total = money_round(line_net * D(take_tabs) / D(total_tabs))
                    done_disc += portion_disc
                    done_total += portion_total
                    row = SaleItem(
                            sale=sale,
                            medicine=med,  # already in hand: the sale JSON reads its unit size without a query
                            sale_id=sale.id,
                            medicine_id=med.id,
                            batch_id=batch.id,
                            medicine_name_en=med.name_en,
                            medicine_name_ar=med.name_ar,
                            batch_number=batch.batch_number,
                            quantity=take_tabs,
                            unit="tablet",
                            tablets_per_box=tpb,
                            tablets_per_strip=int(med.tablets_per_strip or 1),
                            sold_unit=unit,
                            sold_quantity=D(take_tabs) / D(unit_tabs),
                            sold_unit_price=money_for_column(SaleItem.sold_unit_price, unit_sell),
                            unit_price=money_for_column(SaleItem.unit_price, per_tab_sell),
                            unit_cost=money_for_column(SaleItem.unit_cost, unit_cost),
                            discount_amount=money_for_column(SaleItem.discount_amount, portion_disc),
                            line_total=money_for_column(SaleItem.line_total, max(Decimal("0"), portion_total)),
                    )
                    db.add(row)
                    line_rows.append(row)
                    db.add(
                        StockMovement(
                            medicine_id=med.id,
                            batch_id=batch.id,
                            branch_id=payload.branch_id,
                            movement_type="sale",
                            quantity_change=-take_tabs,
                            units_per_box=tablets_per_box(med),
                            **movement_cost(box_cost, med),
                            reference_type="SALE",
                            reference_id=sale.id,
                            reason=f"POS Sale {invoice_number} (FEFO, {take_tabs} tablets)",
                            user_id=current_user.id,
                        )
                    )
                _store_line_tax(line_rows, line_taxes[line_idx], treatments[line_idx], reasons[line_idx], tax_rate_pct)

            box_disc_done = Decimal("0")
            line_rows = []
            for box_i, (batch, take_qty) in enumerate(allocs if unit == "box" else []):
                try:
                    atomic_deduct_batch(db, batch.id, take_qty)
                except ValueError as exc:
                    db.rollback()
                    logging.getLogger("pharmacore").warning("sale stock conflict: %s", exc, exc_info=True)
                    raise ApiError(409, "stock_conflict",
                                   "Another sale took this stock at the same moment. Check the quantity and try again.")

                unit_cost = D(batch.purchase_price if batch.purchase_price is not None else med.purchase_price)
                unit_sell = D(batch.selling_price) if (pricing_policy == "batch_price" and batch.selling_price is not None) else D(med.selling_price)
                total_cost += money_round(unit_cost * D(take_qty))
                if box_i == len(allocs) - 1:
                    portion_discount = item_disc - box_disc_done  # the last batch takes the rounding rest, so lines add up to the invoice
                else:
                    portion_discount = money_round(item_disc * (D(take_qty) / D(item_in.quantity)))
                box_disc_done += portion_discount
                line_total = max(Decimal("0"), money_round(unit_sell * D(take_qty) - portion_discount))

                row = SaleItem(
                        sale=sale,
                        medicine=med,  # already in hand: the sale JSON reads its unit size without a query
                        sale_id=sale.id,
                        medicine_id=med.id,
                        batch_id=batch.id,
                        medicine_name_en=med.name_en,
                        medicine_name_ar=med.name_ar,
                        batch_number=batch.batch_number,
                        quantity=take_qty,
                        tablets_per_box=tablets_per_box(med),
                        tablets_per_strip=int(med.tablets_per_strip or 1),
                        sold_unit="box",
                        sold_quantity=take_qty,
                        sold_unit_price=money_for_column(SaleItem.sold_unit_price, unit_sell),
                        unit_price=money_for_column(SaleItem.unit_price, unit_sell),
                        unit_cost=money_for_column(SaleItem.unit_cost, unit_cost),
                        discount_amount=money_for_column(SaleItem.discount_amount, portion_discount),
                        line_total=money_for_column(SaleItem.line_total, line_total),
                )
                db.add(row)
                line_rows.append(row)
                db.add(
                    StockMovement(
                        medicine_id=med.id,
                        batch_id=batch.id,
                        branch_id=payload.branch_id,
                        movement_type="sale",
                        quantity_change=-take_qty * tablets_per_box(med),
                        units_per_box=tablets_per_box(med),
                        **movement_cost(unit_cost, med),
                        reference_type="SALE",
                        reference_id=sale.id,
                        reason=f"POS Sale {invoice_number} (FEFO)",
                        user_id=current_user.id,
                    )
                )
            _store_line_tax(line_rows, line_taxes[line_idx], treatments[line_idx], reasons[line_idx], tax_rate_pct)

            # Deduplicated low-stock check, through the shared rule: sellable tablets (boxes x pack plus the
            # opened box's loose tablets) against min_stock boxes worth. Counting whole boxes here used to raise
            # "Low Stock" for a shelf holding 1 box and 25 loose tablets of a 30 pack while every other screen
            # said the stock was fine.
            pack = tablets_per_box(med)
            rem_tablets = int(
                db.query(
                    func.coalesce(func.sum(MedicineBatch.quantity * pack + MedicineBatch.loose_units), 0)
                )
                .filter(
                    MedicineBatch.medicine_id == med.id,
                    MedicineBatch.branch_id == payload.branch_id,
                    MedicineBatch.status == "active",
                    MedicineBatch.expiry_date > clock.today(),
                    or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
                )
                .scalar()
                or 0
            )
            # the owner's alert_low_stock switch governs this bell too: the alert scan honours it, and a rule the
            # owner turned off must not keep ringing from the till
            if is_low_stock(med, rem_tablets) and rule_enabled(settings, "low_stock"):
                alert_title_en = f"Low Stock: {med.name_en}"
                existing_unread = (
                    db.query(Notification)
                    .filter(
                        Notification.category == "low_stock",
                        Notification.title_en == alert_title_en,
                        Notification.branch_id == payload.branch_id,
                        Notification.is_read == False,
                    )
                    .first()
                )
                if not existing_unread:
                    db.add(
                        Notification(
                            title_en=alert_title_en,
                            title_ar=f"نقص مخزون: {med.name_ar}",
                            message_en=(
                                f"Remaining stock is {count_en(rem_tablets // pack, 'box', 'boxes')} and "
                                f"{count_en(rem_tablets % pack, 'tablet', 'tablets')} "
                                f"(minimum: {count_en(med.min_stock, 'box', 'boxes')})."
                            ),
                            message_ar=(
                                f"الرصيد المتبقي {count_ar(rem_tablets // pack, 'علبة', 'علبتين', 'علب', 'علبة')} و"
                                f"{count_ar(rem_tablets % pack, 'قرص', 'قرصين', 'أقراص', 'قرص')} "
                                f"(الحد الأدنى: {count_ar(med.min_stock, 'علبة', 'علبتين', 'علب', 'علبة')})."
                            ),
                            category="low_stock",
                            severity="warning",
                            branch_id=payload.branch_id,
                        )
                    )

        sale.total_cost = money_float(total_cost)

        if legacy_zero_tax:
            # One line per sale under a fixed code, so it can be grepped and removed once the tills carry the rate.
            log_audit(db, "tax_rate_zero_from_legacy_client", "sale", str(sale.id),
                      f"Invoice {invoice_number}: the till sent tax_rate 0 and the shop charges {_rate_text(shop_tax)}%; "
                      f"the shop's rate was applied.", user=current_user)

        unpaid = Decimal("0")
        if customer:
            customer.loyalty_points = customer.loyalty_points - payload.redeem_loyalty_points + sale.loyalty_points_earned
            if payload.payment_method == "credit":
                unpaid = max(Decimal("0"), total_amount - paid_dec)
                customer.debt_balance = money_float(D(customer.debt_balance) + unpaid)

        # a discount the cashier put on a line has to come back off that line's parts to the piaster: the split over
        # batches and units rounds, and a rest that lands nowhere is money the shop gave away twice or never (#2088)
        db.flush()
        given: dict = {}
        for _med, item_in, _allocs, item_disc, _unit, _gross in prepared_allocations:
            given[item_in.medicine_id] = given.get(item_in.medicine_id, Decimal("0")) + item_disc
        parts: dict = {}
        for line in sale.items:
            parts[line.medicine_id] = parts.get(line.medicine_id, Decimal("0")) + D(line.discount_amount or 0)
        for med_id, want in given.items():
            if abs(parts.get(med_id, Decimal("0")) - want) > Decimal("0.005"):
                db.rollback()
                raise ApiError(500, "discount_split",
                               f"the line discount on medicine {med_id} was split into {parts.get(med_id, 0)} "
                               f"of {want}")

        log_audit(
            db,
            "SALE_COMPLETED",
            "sale",
            str(sale.id),
            f"Invoice {invoice_number} — {sale.total_amount:.2f} EGP via {payload.payment_method}",
            user=current_user,
        )
        db.commit()
        db.refresh(sale)
        # The e-receipt's UUID is decided here, in the sale's own transaction boundary, because the paper printed at
        # the counter has to carry the UUID ETA will receive (#1772). Best effort: this never fails the sale, and a
        # receipt that cannot be queued leaves the paper saying the invoice was not submitted.
        from app.modules.finance.einvoice_queue import enqueue_sale_receipt_quietly
        enqueue_sale_receipt_quietly(db, sale)
        # a fresh invoice has no returns, so the checkout answer must not pay a query per line to prove it
        out = serialize_sale(sale, current_user, returns_known=False, shop=sale_identity(db, sale))
        if customer:
            # the slip the customer takes home has to say what he owes now and what he owed before this invoice, not
            # just this invoice's share (#1473). Both come from the row this sale just wrote, in the same transaction.
            out["customer_debt_balance"] = money_float(D(customer.debt_balance))
            out["customer_debt_before"] = money_float(D(customer.debt_balance) - unpaid)
        return out


def _like_term(value: str) -> str:
    """The search text as a LIKE pattern that matches what the cashier typed, not what LIKE means by it.

    A `%` or `_` in the box is a character the person typed, so it is escaped rather than treated as a wildcard, and
    a backslash is escaped first so the escape itself survives. An empty box matches everything, which is what an
    empty box means - not nothing.
    """
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_sales(response: Response, branch_id: Optional[int], status: str, limit: int, offset: int, db: Session,
               current_user: User, q: str = "", date_from=None, date_to=None):
    """The invoice history, filtered by what the person at the counter has: the invoice number, the customer's name or
    phone, and a date range (#1949). The filters are applied on the server, so the window the till shows is a page of
    the matches, not the only invoices it can reach.

    Dates are the pharmacy's own wall clock: `Sale.created_at` is stored naive and means local time (app/core/clock.py),
    so the bounds are built from the date as given, with no timezone arithmetic that would move a 23:30 invoice into
    the wrong day.
    """
    if date_from and date_to and date_from > date_to:
        raise ApiError(400, "date_range_invalid", "تاريخ البداية بعد تاريخ النهاية، اعكسهم (date_from must be before date_to)")
    base_q = db.query(Sale)
    if branch_id:
        base_q = base_q.filter(Sale.branch_id == branch_id)
    if status:
        base_q = base_q.filter(Sale.status == status)
    if date_from:
        base_q = base_q.filter(Sale.created_at >= datetime.combine(date_from, time.min))
    if date_to:
        base_q = base_q.filter(Sale.created_at <= datetime.combine(date_to, time.max))
    term = (q or "").strip()
    if term:
        pattern = _like_term(term)
        base_q = (base_q.outerjoin(Customer, Customer.id == Sale.customer_id)
                  .filter(or_(func.coalesce(Sale.invoice_number, "").ilike(pattern, escape="\\"),
                              func.coalesce(Customer.name_ar, "").ilike(pattern, escape="\\"),
                              func.coalesce(Customer.name_en, "").ilike(pattern, escape="\\"),
                              func.coalesce(Customer.phone, "").ilike(pattern, escape="\\"))))
    # newest first, said out loud: the till's window is the top of the list, not whatever order the rows came back in
    base_q = base_q.order_by(Sale.created_at.desc(), Sale.id.desc())
    response.headers["X-Total-Count"] = str(base_q.count())
    rows = (
        base_q.options(
            selectinload(Sale.items).selectinload(SaleItem.return_items),  # one query each, not one per invoice or line
            selectinload(Sale.items).selectinload(SaleItem.medicine),  # the unit size per line, one query for the page
            selectinload(Sale.payments),
            selectinload(Sale.controlled_dispensing),
            selectinload(Sale.returns),  # the refund amounts per return, one query for the page
            selectinload(Sale.claim).joinedload(SaleClaim.company),
            joinedload(Sale.branch),
            joinedload(Sale.customer),
            joinedload(Sale.cashier),
        )
        .offset(offset)
        .limit(limit)
        .all()
    )
    # one read of the settings and one of the frozen identity rows for the whole page: a reprint from the history
    # prints the number each invoice was issued under, not the one the terminal opened with (#2429)
    identities = receipt_identities(db, rows)
    # what came back on each of these invoices, in one query for the page (#2393)
    refunds = refund_totals(db, [s.id for s in rows])
    out = []
    for s in rows:
        data = serialize_sale(s, current_user, shop=identities[s.id])
        returns, amount = refunds.get(s.id, (0, Decimal("0")))
        data["refund"] = refund_view(data["items"], returns, amount)
        out.append(data)
    return out


def refund_sale(sale_id: int, db: Session, current_user: User, reason: Optional[str] = None):
    with WRITE_LOCK:
        owner = db.query(Sale.branch_id, Sale.order_type, Sale.delivery_status, Sale.cash_at_door,
                         Sale.delivery_collected).filter(Sale.id == sale_id).first()
        if owner and not in_own_branch(current_user, owner[0]):
            raise ApiError(404, "sale_not_found", "Sale not found.")  # another branch's invoice is not visible to staff
        if owner:
            returns_service.refuse_while_with_driver(owner[1], owner[2])
            if owner[3] and returns_service.unremitted_delivery_cash(db, sale_id, owner[4]) > 0:
                                raise ApiError(
                    409,
                    "delivery_cash_not_remitted",
                    "الكاش اللي مع السواق لسه ما اتورّدش للدرج: سجّل توريد كاش السواق في الدرج الأول، وبعدين اعمل الاسترداد. "
                    "(The driver still holds this delivery's cash. Take his handover into the drawer first, then refund.)"
                )
        # the money goes back out of a drawer, which can be a different drawer than the one that made the sale
        refund_shift = returns_service.require_open_shift(db, owner[0], current_user) if owner else None
        if db.query(SaleClaim.id).filter(SaleClaim.sale_id == sale_id).first():
                        raise ApiError(
                400,
                "insured_sale_use_returns",
                "الفاتورة دي على شركة تأمين: اعمل مرتجع بدل الاسترداد عشان نصيب الشركة يرجع كمان. "
                "(This invoice is billed to an insurer. Use a return so the company share is reversed too.)"
            )
        if db.query(SaleReturn.id).filter(SaleReturn.sale_id == sale_id).first():
            raise ApiError(400, "sale_has_returns", "This invoice already has returns. Use a return for the rest.")
        # Same guard as a return, and for the same reason: the refund is money moving today, and a closed month must
        # not gain an entry behind the owner's back (#1967 follow-up).
        from app.modules.finance.period_close import assert_expense_day_open  # local: finance.ledger imports this module
        today = clock.today()
        assert_expense_day_open(db, today,
                                f"The accounting month {today.year:04d}-{today.month:02d} of this refund is closed. "
                                f"The owner can reopen it to refund.")
        # Atomic compare-and-swap prevents concurrent double-refund stock inflation!
        res = db.execute(
            update(Sale)
            .where(Sale.id == sale_id, Sale.status == "completed")
            .values(status="refunded", refund_shift_id=refund_shift.id if refund_shift else None)
        )
        if res.rowcount != 1:
            exists = db.query(Sale.id).filter(Sale.id == sale_id).first()
            if not exists:
                raise ApiError(404, "sale_not_found", "Sale not found.")
            raise ApiError(400, "sale_not_completed", "Only completed sales can be refunded.")

        sale = (
            db.query(Sale)
            .options(joinedload(Sale.items), joinedload(Sale.branch), joinedload(Sale.customer), joinedload(Sale.cashier))
            .filter(Sale.id == sale_id)
            .first()
        )
        for it in sale.items:
            # the batch the item was sold from may have been disposed or sent back to the supplier since:
            # restock through the same guarded pour the partial-return flow uses, so the goods land in a
            # live sibling of the lot instead of resurrecting stock inside a dead batch row
            receiving_batch_id = returns_service._put_sale_item_back(db, it, it.quantity) if it.batch_id else None
            db.add(
                StockMovement(
                    medicine_id=it.medicine_id,
                    batch_id=receiving_batch_id or it.batch_id,
                    branch_id=sale.branch_id,
                    movement_type="refund",
                    # the item went back in its own selling unit; the ledger counts tablets
                    quantity_change=it.quantity * returns_service._unit_tablets(db.query(Medicine).filter(Medicine.id == it.medicine_id).first(), it.unit or "box", it),
                    units_per_box=(it.tablets_per_box or tablets_per_box(db.query(Medicine).filter(Medicine.id == it.medicine_id).first())),
                    **movement_cost(returns_service._refund_box_cost(db, it, receiving_batch_id or it.batch_id),
                                    db.query(Medicine).filter(Medicine.id == it.medicine_id).first()),
                    reference_type="REFUND",
                    reference_id=sale.id,
                    reason=f"Authorized refund of {sale.invoice_number}",
                    user_id=current_user.id,
                )
            )

        if sale.customer_id:
            # same lost-update guard as create_sale: the writes below are absolute
            cust = db.query(Customer).filter(Customer.id == sale.customer_id).with_for_update().populate_existing().first()
            if cust:
                from app.modules.pos.shift_read_model import debt_paid_allocation
                # one allocation run serves the points clawback and the debt cancellation below
                alloc = debt_paid_allocation(db, sale)
                paid_points = 0
                if sale.payment_method == "credit":
                    paid_points = int(alloc // Decimal("20"))
                elif sale.cash_at_door:
                    from app.modules.pos.delivery_service import remitted_total
                    paid_points = int((remitted_total(db, sale) + alloc) // Decimal("20"))
                # points earned on money actually paid (debt payments, remitted door cash) go back with it, on
                # top of the invoice points; the balance only ever floors at zero, it never blocks the refund
                cust.loyalty_points = max(0, cust.loyalty_points - sale.loyalty_points_earned + sale.loyalty_points_redeemed - paid_points)
                if sale.payment_method == "credit":
                    # paid-then-refunded: debt payments come back as cash; only the still-unpaid remainder cancels
                    # debt. The split is stored on the sale so later payments cannot move past drawer figures.
                    from app.modules.pos.shift_read_model import credit_down_payment
                    cancelled = max(Decimal("0"), D(sale.total_amount) - credit_down_payment(sale) - alloc)
                    sale.refund_debt_cancelled = money_float(cancelled)
                    cust.debt_balance = money_float(max(Decimal("0"), D(cust.debt_balance) - cancelled))
                if sale.cash_at_door and sale.delivery_status == "delivered" and sale.payment_method != "credit":
                    # a short collection at the door was added to the customer's debt: debt payments come back as
                    # cash and only the still-unpaid shortfall is cancelled
                    from app.modules.pos.delivery_service import expected_cash
                    short = max(Decimal("0"), expected_cash(sale) - D(sale.delivery_collected or 0))
                    cancelled = max(Decimal("0"), short - alloc)
                    sale.refund_debt_cancelled = money_float(cancelled)
                    cust.debt_balance = money_float(max(Decimal("0"), D(cust.debt_balance) - cancelled))

        eptts_service.record_return(db, sale.id, commit=False)  # the packs of a refunded invoice can be sold again, and EDA hears of the return

        log_audit(
            db,
            "SALE_REFUNDED",
            "sale",
            str(sale.id),
            f"Refunded invoice {sale.invoice_number} ({sale.total_amount:.2f} EGP)" + (f" - {reason}" if reason else ""),
            user=current_user,
            severity="warning",
        )
        db.commit()
        db.refresh(sale)
        return serialize_sale(sale, current_user, shop=sale_identity(db, sale))


RECEIPT_PRINTED = "receipt_printed"


def _receipt_prints(db: Session, sale_id: int) -> int:
    """How many times this invoice's receipt has been printed or downloaded. The audit log is the record: who printed
    it, when and how many copies, on the sale itself, so the pharmacy can say which paper is the original (#1700)."""
    from app.models import AuditLog

    return int(db.query(func.count(AuditLog.id)).filter(
        AuditLog.action == RECEIPT_PRINTED, AuditLog.entity_type == "sale", AuditLog.entity_id == str(sale_id)
    ).scalar() or 0)


def _record_print(db: Session, current_user: User, sale_id: int, copies: int, reprint: bool) -> int:
    log_audit(db, RECEIPT_PRINTED, "sale", str(sale_id),
              json.dumps({"copies": int(copies), "reprint": bool(reprint)}), user=current_user)
    db.commit()
    return _receipt_prints(db, sale_id)


def _refund_line(db: Session, sale: Sale, lang: str = "en") -> Optional[str]:
    """What came back to the customer on a refunded invoice: the amount, the rail it went back on and the day.
    A reprint that only says "Status: REFUNDED" above the original total leaves the customer unable to tell what he
    got back (#1700). The wording lives in the paper module so the Arabic paper says it in Arabic, and the insurer's
    own name is passed with it: on an insured invoice the company's share is a named part of the refund, not money the
    customer was handed (#1708)."""
    rows = db.query(SaleReturn).filter(SaleReturn.sale_id == sale.id).order_by(SaleReturn.id).all()
    if not rows:
        return None
    insurer = ""
    claim = getattr(sale, "claim", None)
    company = getattr(claim, "company", None) if claim is not None else None
    if company is not None:
        if str(lang).lower() == "ar":
            insurer = company.name_ar or company.name_en or ""
        else:
            insurer = company.name_en or company.name_ar or ""
    return receipt_refund_line(rows, lang, insurer=insurer)


def record_receipt_print(sale_id: int, copies: int, reprint: bool, db: Session, current_user: User) -> dict:
    """Record one print of an invoice's receipt. The drawer is not touched here: printing paper moves no money, and a
    reprint must not look like a transaction (#1700)."""
    sale = db.query(Sale).filter(Sale.id == sale_id).first()
    if not sale:
        raise ApiError(404, "sale_not_found", "Sale not found.")
    if not in_own_branch(current_user, sale.branch_id):
        raise ApiError(404, "sale_not_found", "Sale not found.")
    count = _record_print(db, current_user, sale_id, copies, reprint)
    return {"sale_id": sale_id, "print_count": count, "is_copy": bool(reprint) or count > 1}


def download_sale_receipt_pdf(sale_id: int, db: Session, current_user: User, lang: Optional[str] = None,
                              copy: bool = False):
    # The branch is loaded because the printed seller block needs its address and its ETA identity.
    sale = (db.query(Sale).options(joinedload(Sale.items), joinedload(Sale.branch))
            .filter(Sale.id == sale_id).first())
    if not sale:
        raise ApiError(404, "sale_not_found", "Sale not found.")
    if not in_own_branch(current_user, sale.branch_id):
        raise ApiError(404, "sale_not_found", "Sale not found.")  # another branch's receipt is not visible to staff
    settings = get_settings_dict(db)
    # No lang on the request means the pharmacy's own setting decides: a shop that works in Arabic prints Arabic
    # without anyone having to remember a parameter, and the seed's "en" keeps today's behaviour exactly.
    lang = lang or settings.get("default_language") or "en"
    from app.modules.finance.einvoice_service import receipt_eta
    # The paper prints the identity frozen with the sale, not today's settings (#2245). A sale that predates the
    # frozen row prints today's settings and carries the sentence that says so, because a reprint that silently shows
    # today's identity is the defect the row exists to remove.
    paper_settings, identity_note = paper_identity(db, SALE_RECEIPT, sale.id, settings, sale.branch, lang)
    # A second print of one invoice is a copy and says so; the first download of a sale is its original (#1700).
    prior = _receipt_prints(db, sale_id)
    is_copy = copy or prior > 0
    copy_line = receipt_copy_line(clock.now(), lang) if is_copy else None
    pdf_bytes = build_sale_receipt_pdf(sale, paper_settings, eta=receipt_eta(sale, paper_settings, db=db), lang=lang,
                                       identity_note=identity_note, copy_line=copy_line,
                                       refund_line=_refund_line(db, sale, lang))
    _record_print(db, current_user, sale_id, 1, is_copy)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={sale.invoice_number}.pdf"},
    )
