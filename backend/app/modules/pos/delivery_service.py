"""Delivery orders: lifecycle after a sale is made with order_type="delivery".

States: assigned -> out_for_delivery -> delivered | failed; assigned|failed -> cancelled;
failed -> assigned (reassignment). delivered and cancelled are terminal. The sale itself is
unchanged: stock and invoice accounting stay as they were at sale time; a cancelled delivery whose
goods never left is refunded through the normal returns flow when the customer cancels the purchase.

Money rule (first iteration): the driver tells us what cash he collected at the door
(delivery_collected on the sale, amount on the delivered event). Remitting that cash into a drawer
is a separate step and not part of this module yet.

Repeating the transition that is already in effect returns the current state without a new event,
so a retried submit after a network drop is safe.
"""
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from decimal import Decimal
from app.core import clock
from app.core.errors import ApiError
from app.core.permissions import has_role
from app.core.security import in_own_branch, log_audit
from app.models import DeliveryEvent, DeliveryRemittance, Driver, Sale, SaleItem, SaleReturn, User
from app.shared.services import D, money_float, money_for_column, money_round

STAFF_ROLES = ("admin", "pharmacist")          # assign, reassign, cancel
QUEUE_ROLES = ("admin", "pharmacist", "assistant")  # branch queue view
ACTIVE_STATES = ("assigned", "out_for_delivery", "failed")

ERR_NOT_DELIVERY = ApiError(400, "not_a_delivery_order", "الطلب ده مش طلب توصيل.")


def _staff(user: User) -> bool:
    return has_role(user, *STAFF_ROLES)


def _driver_of(db: Session, user: User) -> Optional[Driver]:
    return db.query(Driver).filter(Driver.user_id == user.id, Driver.is_active == True).first()  # noqa: E712


def _sale(db: Session, sale_id: int) -> Sale:
    sale = db.get(Sale, sale_id)
    if sale is None or (sale.order_type or "pickup") != "delivery":
        raise ERR_NOT_DELIVERY
    return sale


def _check_branch(user: User, sale: Sale) -> None:
    if not in_own_branch(user, sale.branch_id):
        raise ApiError(403, "branch_forbidden", "The user may only work in their own branch.")


def _event(db: Session, sale: Sale, event: str, actor: User, driver_id: Optional[int], note: str = "",
           amount: Optional[Decimal] = None) -> None:
    db.add(DeliveryEvent(sale_id=sale.id, event=event, actor_id=actor.id, driver_id=driver_id,
                         note=(note or "")[:255], amount=money_float(amount) if amount is not None else None))
    log_audit(db, "DELIVERY_" + event.upper(), "sale", str(sale.id),
              f"Invoice {sale.invoice_number} delivery {event}", user=actor)


def remitted_total(db: Session, sale: Sale) -> Decimal:
    """Cash already handed over for this delivery (summed in the database, not in Python)."""
    total = (db.query(func.coalesce(func.sum(DeliveryRemittance.amount), 0))
             .filter(DeliveryRemittance.sale_id == sale.id).scalar())
    return D(total or 0)


def remitted_totals(db: Session, sale_ids) -> dict:
    """Cash handed over per sale, for a whole list of orders in one grouped query."""
    ids = list(sale_ids)
    if not ids:
        return {}
    rows = (db.query(DeliveryRemittance.sale_id, func.sum(DeliveryRemittance.amount))
            .filter(DeliveryRemittance.sale_id.in_(ids))
            .group_by(DeliveryRemittance.sale_id).all())
    return {sale_id: D(total or 0) for sale_id, total in rows}


def returned_before_delivery_totals(db: Session, sales) -> dict:
    """Value returned before the goods reached the door, per sale, for a whole list of orders in one query.

    A return made while the order was still with the pharmacist comes off the bill the driver collects, so the
    queue has to read it. One grouped query keeps the queue's cost independent of how many orders it lists."""
    ids = [s.id for s in sales]
    if not ids:
        return {}
    rows = (db.query(SaleReturn.sale_id, SaleReturn.created_at, func.sum(SaleReturn.refund_amount))
            .filter(SaleReturn.sale_id.in_(ids))
            .group_by(SaleReturn.sale_id, SaleReturn.created_at).all())
    delivered_at = {s.id: s.delivered_at for s in sales}
    out: dict = {}
    for sale_id, created_at, amount in rows:
        cut = delivered_at.get(sale_id)
        if cut is not None and created_at is not None and created_at > cut:
            continue
        out[sale_id] = out.get(sale_id, Decimal("0")) + D(amount or 0)
    return out


def _event_row(e: DeliveryEvent) -> dict:
    return {"id": e.id, "event": e.event, "actor_id": e.actor_id, "driver_id": e.driver_id,
            "driver_name": e.driver.name if e.driver else "", "note": e.note or "",
            "amount": e.amount, "created_at": e.created_at.isoformat() if e.created_at else None}


def _events_by_sale(db: Session, sale_ids) -> dict:
    """Every delivery event of these orders in one query, with the driver already loaded."""
    ids = list(sale_ids)
    if not ids:
        return {}
    rows = (db.query(DeliveryEvent).options(joinedload(DeliveryEvent.driver))
            .filter(DeliveryEvent.sale_id.in_(ids)).order_by(DeliveryEvent.id).all())
    out: dict = {}
    for e in rows:
        out.setdefault(e.sale_id, []).append(_event_row(e))
    return out


def _sale_loaders() -> tuple:
    """Everything `serialize_sale` reads, loaded up front.

    Without these the queue ran about eight queries per order (branch, customer, cashier, claim, payments,
    controlled dispensing, items, return items) and got slower the busier the shop was."""
    return (
        joinedload(Sale.branch),
        joinedload(Sale.customer),
        joinedload(Sale.cashier),
        joinedload(Sale.claim),
        selectinload(Sale.payments),
        selectinload(Sale.controlled_dispensing),
        selectinload(Sale.items).selectinload(SaleItem.return_items),
        # the serializer now reads the invoice's own returns (#1704); without this line each order in the queue pays
        # its own query for them, which is what turned 14 queries into 209 on a 200-order queue
        selectinload(Sale.returns),
    )


def _serialize_order(db: Session, sale: Sale, events: Optional[list] = None,
                     remitted: Optional[Decimal] = None,
                     returned_before: Optional[Decimal] = None) -> dict:
    from app.modules.pos.sales_service import hide_cost, serialize_sale
    data = hide_cost(serialize_sale(sale))  # the delivery page never needs what the stock cost
    if remitted is None:
        remitted = remitted_total(db, sale)
    collected = D(sale.delivery_collected or 0)
    data["cash_at_door"] = bool(sale.cash_at_door)
    data["delivery_remitted"] = money_float(remitted)
    data["delivery_unremitted"] = money_float(max(Decimal("0"), collected - remitted)) if sale.cash_at_door else 0.0
    # what the driver should come back with, which is not the invoice's gross total once something was returned
    if sale.cash_at_door:
        if returned_before is None:
            returned_before = _returned_before_delivery(sale)
        data["delivery_expected"] = money_float(_cash_due(sale, returned_before))
    else:
        data["delivery_expected"] = 0.0
    data["delivery_events"] = events if events is not None else _events_by_sale(db, [sale.id]).get(sale.id, [])
    return data


def _refuse_if_sale_gone(sale: Sale) -> None:
    """An invoice that was refunded or fully returned has nothing left to deliver: letting the driver go out or
    "deliver" it would ask the customer for the whole bill, or book the unpaid bill as the customer's debt."""
    if (sale.status or "completed") != "completed":
                raise ApiError(
            409,
            "delivery_sale_not_active",
            "الفاتورة دي اترجعت أو اتردّت بالكامل، مفيش حاجة تتسلّم: الغِ التوصيل. "
            "(This invoice was refunded or returned, so there is nothing left to deliver. Cancel the delivery.)"
        )


def _returned_before_delivery(sale: Sale) -> Decimal:
    """Value returned while the goods were still on the way: the customer is not asked to pay for it at the door."""
    from sqlalchemy import func, inspect as sa_inspect
    from app.models import SaleReturn
    session = sa_inspect(sale).session
    if session is None or sale.id is None:
        return Decimal("0")
    q = session.query(func.coalesce(func.sum(SaleReturn.refund_amount), 0)).filter(SaleReturn.sale_id == sale.id)
    if sale.delivered_at is not None:
        q = q.filter(SaleReturn.created_at <= sale.delivered_at)
    return D(q.scalar() or 0)


def _cash_due(sale: Sale, returned_before: Decimal) -> Decimal:
    """The bill at the door with the pre-delivery returns already taken off."""
    if sale.payments:
        due = sum((D(p.amount) for p in sale.payments if p.method == "cash"), Decimal("0")) - D(sale.change_amount or 0)
    elif sale.payment_method == "cash":
        due = D(sale.total_amount) + D(sale.wallet_fee or 0)
    else:
        return Decimal("0")
    if sale.cash_at_door:
        due = max(Decimal("0"), due - returned_before)
    return due


def expected_cash(sale: Sale, net_returns: bool = True) -> Decimal:
    """Cash the driver should come back with: the full bill for cash orders, the cash legs of a split, else zero.
    Goods returned before the delivery came off the bill; a return after it is settled by the return itself.
    A return being written passes net_returns=False: it already subtracts the debt earlier returns cancelled."""
    return _cash_due(sale, _returned_before_delivery(sale) if net_returns else Decimal("0"))


def assign(db: Session, sale_id: int, driver_id: int, note: str, current_user: User) -> dict:
    if not _staff(current_user):
        raise ApiError(403, "role_forbidden", "بس المالك أو الدكتور الصيدلي يقدروا يسندوا طلبات التوصيل.")
    with _locked(db):
        sale = _sale(db, sale_id)
        _check_branch(current_user, sale)
        driver = db.query(Driver).filter(Driver.id == driver_id, Driver.is_active == True).first()
        if not driver:
            raise ApiError(400, "delivery_driver_invalid", "السائق غير موجود أو غير نشط.")
        # a driver's login works in its own branch only (start/deliver run the same guard): assigning across branches
        # would leave the order with someone who gets 403 the moment he taps Start, and nobody notices until the
        # customer calls. A driver with no login has no branch of his own and stays assignable.
        if driver.user_id is not None:
            driver_user = db.get(User, driver.user_id)
            if driver_user is not None and not in_own_branch(driver_user, sale.branch_id):
                raise ApiError(400, "delivery_driver_other_branch",
                               "السائق ده تابع لفرع تاني ومش هيعرف يبدأ الطلب. اختار سائق من فرع الطلب.")
        if sale.delivery_status == "delivered":
            raise ApiError(409, "delivery_already_done", "الطلب ده اتسلّم بالفعل.")
        if sale.delivery_status == "cancelled":
            raise ApiError(409, "delivery_cancelled", "الطلب ده اتلغى.")
        if sale.delivery_status == "assigned" and sale.driver_id == driver.id:
            return _serialize_order(db, sale)  # retried submit: already assigned to this driver
        if sale.delivery_status == "out_for_delivery":
            # the goods are with the driver: reassigning now would strand them and the cash. Mark the run failed first.
            raise ApiError(409, "delivery_state_invalid", "الطلب خرج للتوصيل. سجّله فاشل الأول وبعدها اسنده لسائق تاني.")
        sale.driver_id = driver.id
        sale.driver_name = driver.name[:140]
        sale.delivery_status = "assigned"
        _event(db, sale, "assigned", current_user, driver.id, note)
        db.commit()
        return _serialize_order(db, sale)


def start(db: Session, sale_id: int, current_user: User) -> dict:
    with _locked(db):
        sale = _sale(db, sale_id)
        _check_branch(current_user, sale)
        actor_driver = _driver_of(db, current_user)
        if not _staff(current_user) and (actor_driver is None or actor_driver.id != sale.driver_id):
            raise ApiError(403, "role_forbidden", "الطلب ده مش مسند ليك.")
        if sale.delivery_status == "out_for_delivery":
            return _serialize_order(db, sale)
        if sale.delivery_status != "assigned":
            raise ApiError(409, "delivery_state_invalid", "لازم الطلب يكون مسند الأول.")
        _refuse_if_sale_gone(sale)
        sale.delivery_status = "out_for_delivery"
        _event(db, sale, "out_for_delivery", current_user, sale.driver_id)
        db.commit()
        return _serialize_order(db, sale)


def deliver(db: Session, sale_id: int, collected: Optional[float], note: str, current_user: User) -> dict:
    with _locked(db):
        sale = _sale(db, sale_id)
        _check_branch(current_user, sale)
        actor_driver = _driver_of(db, current_user)
        if not _staff(current_user) and (actor_driver is None or actor_driver.id != sale.driver_id):
            raise ApiError(403, "role_forbidden", "الطلب ده مش مسند ليك.")
        if sale.delivery_status == "delivered":
            return _serialize_order(db, sale)
        if sale.delivery_status != "out_for_delivery":
            raise ApiError(409, "delivery_state_invalid", "الطلب لازم يكون خارج للتوصيل.")
        _refuse_if_sale_gone(sale)
        amount = money_round(D(collected)) if collected is not None else expected_cash(sale)
        if sale.cash_at_door:
            due = expected_cash(sale)
            if amount > due:
                raise ApiError(409, "delivery_overcollected",
                               f"The bill is {money_float(due):.2f} EGP; the driver cannot have collected {money_float(amount):.2f}. "
                               "Enter the amount of the bill (give the change back at the door).")
            if amount < due:
                # money the customer did not hand over must not vanish: it becomes the customer's debt
                if not sale.customer_id:
                                        raise ApiError(
                        409,
                        "delivery_shortfall_needs_customer",
                        "السواق حصّل أقل من قيمة الفاتورة والطلب ده مش عليه عميل يشيل الفرق: ضيف عميل للطلب أو خد المبلغ كامل. "
                        "(The driver collected less than the bill and this order has no customer to carry the difference. Add a customer to the order or take the full amount.)"
                    )
                from app.models import Customer
                short = money_round(due - amount)
                # locked, fresh read: the debt write below is absolute and races with debt payments
                cust = db.get(Customer, sale.customer_id, with_for_update=True, populate_existing=True)
                if cust is not None and short > 0:
                    cust.debt_balance = money_float(D(cust.debt_balance) + short)
                    log_audit(db, "DELIVERY_SHORTFALL", "sale", str(sale.id),
                              f"Invoice {sale.invoice_number}: {money_float(short):.2f} EGP short at the door, added to the customer's debt",
                              user=current_user, severity="warning")
        sale.delivery_status = "delivered"
        sale.delivered_at = clock.now()
        sale.delivery_collected = money_float(amount)
        _event(db, sale, "delivered", current_user, sale.driver_id, note, amount)
        db.commit()
        return _serialize_order(db, sale)


def remit(db: Session, sale_id: int, amount: Decimal, note: str, current_user: User, idem_key: Optional[str] = None) -> dict:
    """The driver hands the cash he collected into a drawer. This is the only way a pay-at-the-door invoice becomes drawer cash."""
    if not has_role(current_user, *STAFF_ROLES, "cashier", "assistant"):
        raise ApiError(403, "role_forbidden", "Only staff working a drawer can take a driver's cash.")
    from app.core.database import WRITE_LOCK
    from app.modules.pos.shift_lifecycle import open_shift_for
    key = (idem_key or "").strip() or None
    with WRITE_LOCK:
        if key:
            prior = db.query(DeliveryRemittance).filter(DeliveryRemittance.idempotency_key == key).first()
            if prior:
                if prior.sale_id != sale_id:
                    raise ApiError(422, "idempotency_key_reused", "This idempotency key was used for another delivery.")
                return _serialize_order(db, db.get(Sale, sale_id))
        sale = _sale(db, sale_id)
        _check_branch(current_user, sale)
        if not sale.cash_at_door:
                        raise ApiError(
                400,
                "delivery_no_cash_due",
                "فلوس الطلب ده اتاخدت في الكاشير: مفيش حاجة السواق يورّدها، راجع الفاتورة في الكاشير لو فيه فرق. "
                "(This order's money was taken at the register; there is nothing to hand over.)"
            )
        if sale.delivery_status != "delivered":
                        raise ApiError(
                409,
                "delivery_not_delivered",
                "السواق بيورّد الكاش بعد ما التسليم يتعلّم تم: علّم التسليم تم الأول. "
                "(The driver hands the cash over after the delivery is marked delivered.)"
            )
        drawer = open_shift_for(db, sale.branch_id, current_user, lock=True)  # cash goes into a drawer; the row lock serializes against shift close, like a sale
        collected = D(sale.delivery_collected or 0)
        already = remitted_total(db, sale)
        remaining = max(Decimal("0"), collected - already)
        value = money_round(D(amount))
        if value <= 0:
            raise ApiError(422, "remittance_amount_invalid", "The amount handed over must be at least 0.01 EGP.")
        if value > remaining:
            raise ApiError(409, "remittance_exceeds_collected",
                           f"The driver still owes {money_float(remaining):.2f} EGP of this delivery; cannot take {money_float(value):.2f}.")
        db.add(DeliveryRemittance(sale_id=sale.id, branch_id=sale.branch_id, shift_id=drawer.id, user_id=current_user.id,
                                  amount=money_for_column(DeliveryRemittance.amount, value), note=(note or "")[:255], idempotency_key=key))
        # points follow money actually paid, like a debt payment
        if sale.customer_id:
            from app.models import Customer
            # locked, fresh read: the points write below is absolute and races with sales/returns/payments
            cust = db.get(Customer, sale.customer_id, with_for_update=True, populate_existing=True)
            points = int((already + value) // Decimal("20")) - int(already // Decimal("20"))  # parts add up to the whole
            if cust is not None and points > 0:
                cust.loyalty_points = int(cust.loyalty_points or 0) + points
        log_audit(db, "DELIVERY_REMITTED", "sale", str(sale.id),
                  f"Invoice {sale.invoice_number}: {money_float(value):.2f} EGP handed over into drawer {drawer.id}", user=current_user)
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - a raced duplicate key is a replay, not an error the cashier should see
            db.rollback()
            if key and db.query(DeliveryRemittance).filter(DeliveryRemittance.idempotency_key == key).first():
                return _serialize_order(db, db.get(Sale, sale_id))
            raise
        db.refresh(sale)
        return _serialize_order(db, sale)


def fail(db: Session, sale_id: int, note: str, current_user: User) -> dict:
    with _locked(db):
        sale = _sale(db, sale_id)
        _check_branch(current_user, sale)
        actor_driver = _driver_of(db, current_user)
        if not _staff(current_user) and (actor_driver is None or actor_driver.id != sale.driver_id):
            raise ApiError(403, "role_forbidden", "الطلب ده مش مسند ليك.")
        if sale.delivery_status == "failed":
            return _serialize_order(db, sale)
        if sale.delivery_status != "out_for_delivery":
            raise ApiError(409, "delivery_state_invalid", "الطلب لازم يكون خارج للتوصيل.")
        sale.delivery_status = "failed"
        _event(db, sale, "failed", current_user, sale.driver_id, note)
        db.commit()
        return _serialize_order(db, sale)


def cancel(db: Session, sale_id: int, note: str, current_user: User) -> dict:
    if not _staff(current_user):
        raise ApiError(403, "role_forbidden", "بس المالك أو الدكتور الصيدلي يقدروا يلغوا طلب توصيل.")
    with _locked(db):
        sale = _sale(db, sale_id)
        _check_branch(current_user, sale)
        if sale.delivery_status == "cancelled":
            return _serialize_order(db, sale)
        if sale.delivery_status not in ("assigned", "failed", ""):
            raise ApiError(409, "delivery_state_invalid", "مينفعش إلغاء طلب خرج للتوصيل أو اتسلّم.")
        sale.delivery_status = "cancelled"
        _event(db, sale, "cancelled", current_user, sale.driver_id, note)
        db.commit()
        return _serialize_order(db, sale)


def queue(db: Session, branch_id: int, current_user: User) -> list:
    """Open delivery work for a branch. Staff and assistants see the branch queue; a driver sees only his own.

    A delivered pay-at-the-door order stays on the queue until the driver hands the cash over: the handover only
    happens after delivery, so without it the money would have nowhere to land."""
    # delivered orders are only interesting while the driver still owes cash for them
    statuses = or_(Sale.delivery_status.in_(ACTIVE_STATES),
                   and_(Sale.delivery_status == "delivered", Sale.cash_at_door == True))  # noqa: E712
    if has_role(current_user, "delivery") and not _staff(current_user):
        driver = _driver_of(db, current_user)
        if driver is None:
            return []
        q = db.query(Sale).filter(Sale.branch_id == branch_id, Sale.order_type == "delivery",
                                  statuses, Sale.driver_id == driver.id)
    else:
        if not has_role(current_user, *QUEUE_ROLES):
            raise ApiError(403, "role_forbidden", "Permission denied.")
        if not in_own_branch(current_user, branch_id):
            raise ApiError(403, "branch_forbidden", "The user may only work in their own branch.")
        q = db.query(Sale).filter(Sale.branch_id == branch_id, Sale.order_type == "delivery", statuses)
    rows = q.options(*_sale_loaders()).order_by(Sale.created_at).all()
    if not rows:
        return []
    # one grouped query for every order's handovers, one for every order's events: the cost no longer grows with the queue
    sums = remitted_totals(db, [s.id for s in rows])
    keep = [s for s in rows
            if s.delivery_status != "delivered" or D(s.delivery_collected or 0) - sums.get(s.id, Decimal("0")) > 0]
    events = _events_by_sale(db, [s.id for s in keep])
    returned = returned_before_delivery_totals(db, keep)
    return [_serialize_order(db, s, events=events.get(s.id, []), remitted=sums.get(s.id, Decimal("0")),
                             returned_before=returned.get(s.id, Decimal("0"))) for s in keep]


def history(db: Session, sale_id: int, current_user: User) -> list:
    sale = _sale(db, sale_id)
    _check_branch(current_user, sale)
    if not _staff(current_user):
        # the events carry driver names, notes and cash amounts: a driver reads only his own order, like the queue
        actor_driver = _driver_of(db, current_user)
        if has_role(current_user, "delivery"):
            if actor_driver is None or actor_driver.id != sale.driver_id:
                raise ApiError(403, "role_forbidden", "الطلب ده مش مسند ليك.")
        elif not has_role(current_user, *QUEUE_ROLES):
            raise ApiError(403, "role_forbidden", "Permission denied.")
    return _events_by_sale(db, [sale.id]).get(sale.id, [])


def _locked(db: Session):
    """Serialize transitions the same way sales are serialized (WRITE_LOCK covers SQLite's desktop deployment)."""
    from app.core.database import WRITE_LOCK
    return WRITE_LOCK
