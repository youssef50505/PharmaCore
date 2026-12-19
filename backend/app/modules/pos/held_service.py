"""Held invoices: a cart parked at the till while the customer steps away.

A hold is a saved cart and nothing else. It never reserves stock, never touches the drawer, the ledger or the
customer's debt, and it never creates an invoice: the sale is still made by `POST /api/sales`, which prices and books
it exactly like any other sale. What the hold carries is the cart as the till sent it plus the figure the till
showed, and when it is resumed every line is priced again from the catalogue - a cart that waited through a price
change comes back at today's price and the screen is told which lines moved, so nobody bills the customer a price he
was never quoted.

A hold belongs to the branch and to the drawer that parked it, is listed for its branch (the owner sees every
branch), can be discarded with a reason, and expires after `held_invoice_ttl_hours` so yesterday's carts never crowd
the till. Every hold, resume, discard and expiry leaves an audit line.
"""
import json
from datetime import timedelta
from typing import Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from decimal import Decimal
from app.core import clock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import has_role, is_owner
from app.core.security import in_own_branch, log_audit
from app.models import Branch, Customer, HeldInvoice, Medicine, User
from app.models.insurance import CustomerPolicy, InsuranceCompany
from app.modules.pos import insurance_service
from app.modules.pos.cart_tax import cart_tax
from app.modules.pos.counter_refusals import LOYALTY_POINT_VALUE, enforce_discount_caps, refuse_over_credit_limit
from app.modules.pos.shift_lifecycle import open_drawer_or_none, open_shift_for
from app.shared.services import (
    D,
    get_settings_dict,
    money_float,
    money_round,
    serialize_medicine,
    tablets_per_box,
    unit_size,
    money_for_column,
)

STAFF = ("admin", "pharmacist", "cashier", "shift_manager")
DEFAULT_TTL_HOURS = 24
LIST_LIMIT = 200


def _require_staff(user: User) -> None:
    if not has_role(user, *STAFF):
        raise ApiError(403, "role_forbidden", "Your role cannot work the till.")


def _ttl_hours(db: Session) -> int:
    """How long a parked cart waits before it drops off the list (owner setting, 1-168 hours)."""
    try:
        raw = get_settings_dict(db).get("held_invoice_ttl_hours", DEFAULT_TTL_HOURS)
        return max(1, min(168, int(float(raw or DEFAULT_TTL_HOURS))))
    except (TypeError, ValueError):
        return DEFAULT_TTL_HOURS


def _pct(value) -> str:
    """A percentage the way the till writes it: 100, 50, 62.5 - no trailing zeros to read past."""
    return f"{D(value).normalize():f}"


def _insurance_snapshot(cart: dict, policy_id) -> Optional[dict]:
    """What the cover was when the cart was parked: the percentage and the customer's share.

    Without it a resume cannot tell that the cover moved while the cart waited, and a customer who was quoted one
    price comes back to another one in silence.
    """
    ins = cart.get("insurance")
    if not ins or not policy_id:
        return None
    return {"policy_id": policy_id, "coverage_pct": ins["coverage_pct"],
            "customer_share": cart["customer_share"], "total": cart["total"]}


def _cover_notice(snapshot: Optional[dict], cart: dict) -> Optional[dict]:
    """The cover moved under a parked cart: name the old and the new figures.

    A notice, not a gate. The sale is valid - the cover is whatever the insurer says today - but a cart that comes
    back at a different price for the customer must never change quietly.
    """
    ins = cart.get("insurance")
    if not snapshot or not ins:
        return None  # no cover when it was parked, or none now: the dead-policy notice already speaks for that cart
    old_pct, new_pct = D(snapshot.get("coverage_pct") or 0), D(ins["coverage_pct"])
    share = D(cart["customer_share"])
    if old_pct != new_pct:
        return {"code": "held_coverage_changed", "blocking": False,
                "old_coverage_pct": money_float(old_pct), "new_coverage_pct": money_float(new_pct),
                "customer_share": money_float(share),
                "message_ar": f"التغطية اتغيرت من {_pct(old_pct)} لـ{_pct(new_pct)}: نصيب العميل بقى {money_float(share):.2f} جنيه.",
                "message_en": f"The coverage changed from {_pct(old_pct)} to {_pct(new_pct)}: the customer's share is "
                              f"now {money_float(share):.2f} EGP."}
    old_total, old_share = D(snapshot.get("total") or 0), D(snapshot.get("customer_share") or 0)
    if old_total <= 0:
        return None
    # same percentage, a different slice of the bill: a claim cap (or the company's default) moved while it waited
    if abs(share - money_round(D(cart["total"]) * old_share / old_total)) <= Decimal("0.01"):
        return None
    return {"code": "held_share_changed", "blocking": False,
            "old_customer_share": money_float(old_share), "customer_share": money_float(share),
            "message_ar": f"حصة التأمين من الفاتورة اتغيرت: نصيب العميل بقى {money_float(share):.2f} جنيه "
                          f"بدل {money_float(old_share):.2f} جنيه.",
            "message_en": f"The insurer's share of this invoice changed: the customer now pays "
                          f"{money_float(share):.2f} EGP instead of {money_float(old_share):.2f} EGP."}


def _cart_tax_rate(db: Session, payload) -> Decimal:
    """The rate the estimate uses: the owner's setting, unless the till sent one."""
    settings = get_settings_dict(db)
    try:
        tax_rate = D(settings.get("tax_rate", "0") or "0")
    except Exception:
        tax_rate = Decimal("0")
    sent_tax = D(getattr(payload, "tax_rate", 0) or 0)
    if sent_tax:
        tax_rate = sent_tax  # the estimate only needs a number; the sale refuses a rate the owner did not set
    return tax_rate


def _missing_line(med, item, unit: str) -> dict:
    """A cart line the till cannot price: the medicine is gone, switched off, or not sold in that unit.

    The name is kept when the medicine still exists: the refusal has to be able to tell the pharmacist which line to
    re-ring, and the held payload only stores the id."""
    return {"medicine_id": item.medicine_id,
            "name_en": (med.name_en or "") if med is not None else "",
            "name_ar": (med.name_ar or "") if med is not None else "",
            "unit": unit, "quantity": item.quantity, "unit_price": 0.0, "line_total": 0.0, "missing": True}


def _cart_line(db: Session, branch_id: int, item) -> tuple[dict, Optional[dict], Decimal, Decimal, str]:
    """One cart line priced from the catalogue, the stock row it needs, its gross, its line discount and its
    tax treatment.

    The stock row is None for a line that cannot be priced."""
    med = db.query(Medicine).filter(Medicine.id == item.medicine_id).first()
    unit = (item.unit or "box").lower()
    if med is None or not med.is_active:
        return _missing_line(med, item, unit), None, Decimal("0"), Decimal("0"), "shop"
    try:
        if unit == "box":
            unit_price = money_round(D(med.selling_price))
            needed = item.quantity * tablets_per_box(med)
        else:
            size = unit_size(med, unit)
            unit_price = money_round(D(med.selling_price) * D(size) / D(tablets_per_box(med)))
            needed = item.quantity * size
    except ValueError:
        return _missing_line(med, item, unit), None, Decimal("0"), Decimal("0"), "shop"
    line_gross = money_round(unit_price * D(item.quantity))
    line_disc = money_round(D(item.discount_amount))
    if line_disc > line_gross:
        line_disc = line_gross
    need = {"medicine_id": med.id, "name_en": med.name_en or "", "name_ar": med.name_ar or "",
            "available_tablets": int(serialize_medicine(med, branch_id)["available_tablets"]),
            "needed_tablets": int(needed), "ok": True}
    line = {"medicine_id": med.id, "name_en": med.name_en or "", "name_ar": med.name_ar or "", "unit": unit,
            "quantity": item.quantity, "unit_price": money_float(unit_price),
            "line_total": money_float(money_round(line_gross - line_disc)), "missing": False}
    return line, need, line_gross, line_disc, (getattr(med, "tax_treatment", None) or "shop")


def _insurance_share(db: Session, payload, total: Decimal, out: dict) -> None:
    """Split the total between the customer and the policy, when the till sent a policy that still covers."""
    if not (getattr(payload, "insurance_policy_id", None) and getattr(payload, "customer_id", None)):
        return
    try:
        plan = insurance_service.plan_claim(db, payload.customer_id, payload.insurance_policy_id, total)
    except ApiError:
        plan = None  # a policy that lapsed while the cart waited: the sale will say so when it is completed
    if not plan:
        return
    out["company_share"] = money_float(plan["company_share"])
    out["customer_share"] = money_float(plan["customer_share"])
    out["insurance"] = {"company_id": plan["company"].id, "company_name_en": plan["company"].name_en,
                        "company_name_ar": plan["company"].name_ar, "coverage_pct": money_float(plan["pct"]),
                        "company_share": money_float(plan["company_share"]),
                        "customer_share": money_float(plan["customer_share"])}


def _price_cart(db: Session, branch_id: int, payload, pricing_policy: str = "default_price") -> dict:
    """Price the cart from today's catalogue without allocating, locking or reserving anything.

    This is the figure the till shows. It is not the invoice: `POST /api/sales` prices and allocates again when the
    sale is completed, so a cart priced here can never become a bill by itself.
    """
    tax_rate = _cart_tax_rate(db, payload)
    lines, stock = [], []
    # one stock row per medicine, not per till item: a line with boxes and strips of the same medicine is stored as
    # two items, and comparing each of them with the branch total on its own lets a cart that cannot be sold come back
    # "ok" (issue #1125). The row keeps the tablets the whole cart needs, which is what the till keys on.
    stock_by_med: dict[int, dict] = {}
    gross = item_discounts = Decimal("0")
    line_nets, treatments = [], []
    for item in payload.items:
        line, need, line_gross, line_disc, treatment = _cart_line(db, branch_id, item)
        gross += line_gross
        item_discounts += line_disc
        line_nets.append(max(Decimal("0"), money_round(line_gross - line_disc)))
        treatments.append(treatment)
        if need is not None:
            row = stock_by_med.get(need["medicine_id"])
            if row is None:
                row = need
                stock_by_med[need["medicine_id"]] = row
                stock.append(row)  # first appearance order, so the screen lists the cart's medicines in cart order
            else:
                row["needed_tablets"] += need["needed_tablets"]
            row["ok"] = row["needed_tablets"] <= row["available_tablets"]
        lines.append(line)

    net_subtotal = money_round(gross - item_discounts)
    invoice_discount = min(money_round(D(payload.discount_amount)), net_subtotal)
    # The rule the sale charges with (#2208): a line carries the rate only when its own treatment says so, so a cart
    # of exempt medicines is quoted the figure the invoice collects, not the shop rate on the whole cart.
    taxable, tax, line_taxes = cart_tax(line_nets, treatments, invoice_discount, tax_rate)
    total = money_round(taxable + tax)
    out = {"lines": lines, "stock": stock, "gross": money_float(gross), "item_discounts": money_float(item_discounts),
           "invoice_discount": money_float(invoice_discount), "tax_rate": money_float(tax_rate),
           "tax": money_float(tax), "total": money_float(total), "customer_share": money_float(total),
           "company_share": 0.0, "insurance": None, "treatments": list(treatments),
           "line_taxes": [money_float(t) for t in line_taxes]}
    _insurance_share(db, payload, total, out)
    return out


def _person(user: Optional[User]) -> dict:
    if user is None:
        return {"id": None, "en": "", "ar": ""}
    return {"id": user.id, "en": user.full_name_en or user.username, "ar": user.full_name_ar or user.full_name_en or user.username}


def _total_moved_notice(parked: dict, parked_total: Decimal, cart: dict) -> Optional[dict]:
    """The slip's figure is not the bill any more. Numbers first, reason second: a cashier reads this with a customer
    in front of them."""
    now_total = money_round(D(cart["total"]))
    if parked_total <= 0 or now_total == money_round(parked_total):
        return None
    old_rate = parked.get("tax_rate")
    new_rate = cart.get("tax_rate")
    if old_rate is None or money_round(D(old_rate)) == money_round(D(new_rate)):
        # a line that was re-priced is already named line by line in `price_changes`, and the till must not be gated
        # on it; a rate that moved under the whole cart had nothing saying so until now (#1722)
        return None
    reason_ar = f"نسبة الضريبة بقت {money_float(D(new_rate)):.2f}٪ بدل {money_float(D(old_rate)):.2f}٪."
    reason_en = f"The tax rate is now {money_float(D(new_rate)):.2f}% instead of {money_float(D(old_rate)):.2f}%."
    return {"code": "held_total_changed", "blocking": False,
            "parked_total": money_float(parked_total), "current_total": money_float(now_total),
            "message_ar": f"الإجمالي بقى {money_float(now_total):.2f} جنيه بدل {money_float(parked_total):.2f} جنيه. {reason_ar}",
            "message_en": f"The total is now {money_float(now_total):.2f} EGP instead of {money_float(parked_total):.2f} EGP. {reason_en}"}


def _settings_tax_rate(db: Session) -> Decimal:
    try:
        return D(get_settings_dict(db).get("tax_rate", "0") or "0")
    except Exception:
        return Decimal("0")


def _estimate_stale(payload: dict, parked_total: Decimal, tax_rate_now: Decimal) -> bool:
    """Would this cart cost something else at today's rate? Tax only, from the stored lines: no catalogue read, so
    the list can ask it of every row.

    A row parked before the lines carried prices has nothing to re-price, so it falls back to the rate it was parked
    with - the figure in the list is only worth a marker when we can say it moved (#1722)."""
    lines = payload.get("items") or []
    priced = [i for i in lines if money_round(D(i.get("unit_price") or 0)) > 0]
    if not lines or len(priced) != len(lines):
        parked_rate = (payload.get("parked_estimate") or {}).get("tax_rate")
        return parked_rate is not None and money_round(D(parked_rate)) != money_round(tax_rate_now)
    gross = sum((money_round(D(i["unit_price"]) * D(i.get("quantity") or 0)) for i in priced), Decimal("0"))
    item_disc = sum((min(money_round(D(i.get("discount_amount") or 0)),
                         money_round(D(i["unit_price"]) * D(i.get("quantity") or 0))) for i in priced), Decimal("0"))
    net = money_round(gross - item_disc)
    invoice_discount = min(money_round(D(payload.get("discount_amount") or 0)), net)
    treatments = (payload.get("parked_estimate") or {}).get("treatments") or []
    if len(treatments) != len(priced):
        # a row parked before the estimate recorded its treatments: the shop rate on the whole cart is all we can say
        treatments = ["shop"] * len(priced)
    line_nets = [max(Decimal("0"), money_round(D(i["unit_price"]) * D(i.get("quantity") or 0)
                                               - min(money_round(D(i.get("discount_amount") or 0)),
                                                     money_round(D(i["unit_price"]) * D(i.get("quantity") or 0)))))
                 for i in priced]
    taxable, tax, _line_taxes = cart_tax(line_nets, treatments, invoice_discount, tax_rate_now)
    now_total = money_round(taxable + tax)
    return now_total != money_round(parked_total)


def _stored_line(item: dict) -> dict:
    """One stored cart line as the till showed it: the price the customer was quoted, no catalogue read."""
    unit_price = D(item.get("unit_price") or 0)
    quantity = D(item.get("quantity") or 0)
    discount = D(item.get("discount_amount") or 0)
    return {"medicine_id": item.get("medicine_id"), "unit": item.get("unit") or "box",
            "quantity": item.get("quantity") or 0, "unit_price": money_float(unit_price),
            "discount_amount": money_float(discount),
            "line_total": money_float(money_round(unit_price * quantity - discount))}


def _customer_names(customer: Optional[Customer], row: HeldInvoice) -> tuple:
    """The name the till shows and the name the Arabic screen shows, each falling back to the other. A cart parked
    for no customer keeps the name the till typed, and has no Arabic one."""
    if not customer:
        return (row.customer_name or ""), ""
    return (customer.name_en or customer.name_ar), (customer.name_ar or customer.name_en)


def _estimate_figures(payload: dict, row: HeldInvoice, cart: Optional[dict],
                      tax_rate_now: Decimal) -> dict:
    """What the slip said when the cart was parked, and what the same cart costs today once it has been priced. The
    list does not price the cart: it only asks whether the stored figure still holds at today's rate."""
    parked_total = money_round(D(row.estimated_total or 0))
    current_total = money_round(D(cart["total"])) if cart is not None else None
    return {"estimated_total": money_float(parked_total),
            "current_total": money_float(current_total) if current_total is not None else None,
            "estimate_changed": current_total is not None and current_total != parked_total,
            "estimate_stale": cart is None and _estimate_stale(payload, parked_total, tax_rate_now)}


def _parked_money(payload: dict) -> dict:
    """The money the cart was parked with, so a resumed cart comes back on the method the customer was told instead
    of on the till's default. `sale_payload` is not the place for it: the server rewrites that payload's amount_paid
    to the customer's share for everything but a credit sale."""
    return {"payment_method": (payload.get("payment_method") or "cash"),
            "amount_paid": money_float(D(payload.get("amount_paid") or 0)),
            "payments": payload.get("payments") or []}


def _row_stamps(row: HeldInvoice) -> dict:
    """When the cart was parked, when it stops being offered, when it came back, and why it was thrown away."""
    return {"created_at": row.created_at.isoformat() if row.created_at else None,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "resumed_at": row.resumed_at.isoformat() if row.resumed_at else None,
            "discard_reason": row.discard_reason or ""}


def held_out(db: Session, row: HeldInvoice, cart: Optional[dict] = None,
             tax_rate_now: Optional[Decimal] = None) -> dict:
    """One held invoice as the till and the owner see it. `cart` prices it from today's catalogue; without it the
    stored lines and the figure the till showed are returned."""
    try:
        payload = json.loads(row.payload or "{}")
    except ValueError:
        payload = {}
    stored = payload.get("items") or []
    if cart is None:
        items_out = [_stored_line(i) for i in stored]
        cart_out = None
    else:
        items_out = cart["lines"]
        cart_out = cart
    customer = db.get(Customer, row.customer_id) if row.customer_id else None
    name, name_ar = _customer_names(customer, row)
    if tax_rate_now is None:
        tax_rate_now = _settings_tax_rate(db)
    return {
        "id": row.id, "status": row.status, "branch_id": row.branch_id,
        "shift_id": row.shift_id, "register_id": row.register_id,
        "customer_id": row.customer_id,
        "customer_name": name,
        "customer_name_ar": name_ar,
        "note": row.note or "",
        "item_count": int(row.item_count or 0),
        **_estimate_figures(payload, row, cart, tax_rate_now),
        **_parked_money(payload),
        "items": items_out,
        "estimate": cart_out,
        "created_by": _person(db.get(User, row.created_by) if row.created_by else None),
        **_row_stamps(row),
    }


def _expire_row(db: Session, row: HeldInvoice) -> bool:
    """A cart past its expiry stops being offered to the till, with one audit line. Returns True when it expired.
    Conditional UPDATE: a row this session read as 'held' may already have been decided by another till."""
    if row.status != "held" or row.expires_at is None or row.expires_at >= clock.now():
        return False
    res = db.execute(
        update(HeldInvoice).where(HeldInvoice.id == row.id, HeldInvoice.status == "held").values(status="expired")
    )
    if res.rowcount != 1:
        db.rollback()
        return False
    row.status = "expired"
    log_audit(db, "HELD_INVOICE_EXPIRED", "held_invoice", str(row.id),
              f"{row.item_count} items parked at the till expired", severity="info")
    return True


def expire_stale(db: Session, branch_id: Optional[int] = None) -> int:
    """Mark every cart that waited past its expiry. Called by the list, so a hold never sits in front of the till."""
    q = db.query(HeldInvoice).filter(HeldInvoice.status == "held", HeldInvoice.expires_at.isnot(None),
                                     HeldInvoice.expires_at < clock.now())
    if branch_id:
        q = q.filter(HeldInvoice.branch_id == branch_id)
    rows = q.limit(500).all()
    if not rows:
        return 0
    with WRITE_LOCK:
        changed = 0
        for row in rows:
            if _expire_row(db, row):
                db.commit()  # per row: a row another till decided first rolls back only its own attempt
                changed += 1
    return changed


def hold(db: Session, payload, user: User) -> dict:
    """Park a cart at the till. Nothing is reserved and nothing is booked."""
    _require_staff(user)
    if not in_own_branch(user, payload.branch_id):
        raise ApiError(403, "branch_forbidden", "The user may only sell in their own branch.")
    if not payload.items:
        raise ApiError(400, "held_invoice_empty", "A held invoice needs at least one line.")
    branch = db.query(Branch).filter(Branch.id == payload.branch_id, Branch.is_active == True).first()  # noqa: E712
    if not branch:
        raise ApiError(400, "branch_invalid", "Invalid or inactive branch.")
    settings = get_settings_dict(db)
    cart = _price_cart(db, payload.branch_id, payload, settings.get("pricing_policy", "default_price"))
    missing = [line["medicine_id"] for line in cart["lines"] if line.get("missing")]
    if missing:
        raise ApiError(404, "medicine_not_found", f"Medicine #{missing[0]} not found or no longer sold.")
    # The parked slip is the price the customer was told, so the money rules answer to the same checks as the sale: a
    # cart the person parking it could never ring must not become a slip in a customer's hand. Stock is not one of
    # them - a short cart is an order waiting on a delivery, and the sale refuses it when it is rung.
    #
    # The points on the slip are part of that price. The sale refuses a redemption past the customer's balance, and one
    # that discounts more than the invoice is worth; the hold asks the same two questions while the customer is still
    # at the counter, instead of parking a cart nobody can ring when he comes back for it.
    loyalty_discount = Decimal("0")
    if payload.customer_id and payload.redeem_loyalty_points > 0:
        points_customer = db.get(Customer, payload.customer_id)
        if points_customer is None:
            raise ApiError(404, "customer_not_found", "Customer not found.")
        if payload.redeem_loyalty_points > points_customer.loyalty_points:
            raise ApiError(400, "loyalty_insufficient", "Insufficient customer loyalty points.")
        loyalty_discount = money_round(D(payload.redeem_loyalty_points) * LOYALTY_POINT_VALUE)
    enforce_discount_caps(
        user, D(cart["gross"]), D(cart["item_discounts"]) + D(cart["invoice_discount"]), loyalty_discount
    )

    with WRITE_LOCK:
        drawer = open_drawer_or_none(db, payload.branch_id, user)  # the drawer that parks it, when there is one
        customer_name = (payload.customer_name or "").strip()[:140]
        if payload.customer_id:
            customer = db.get(Customer, payload.customer_id)
            if not customer:
                raise ApiError(404, "customer_not_found", "Customer not found.")
            customer_name = (customer.name_en or customer.name_ar or "")[:140]
            if (payload.payment_method or "").lower() == "credit":
                # the debt this cart would add, on the figure the till is showing: the sale refuses the same way
                refuse_over_credit_limit(customer, D(cart["customer_share"]) - D(payload.amount_paid or 0))
        now = clock.now()
        # the parked lines carry the price the estimate was made of, so the slip, its lines and the figure the
        # customer was told are the same numbers - and a later resume can say which line moved (#1722)
        for item, line in zip(payload.items, cart["lines"]):
            item.unit_price = line["unit_price"]
        stored_payload = payload.model_dump(mode="json")
        stored_payload["parked_estimate"] = {"total": money_float(cart["total"]),
                                             "tax_rate": money_float(cart["tax_rate"]),
                                             # the treatments the figure was quoted with, so a later rate change is
                                             # re-priced line by line without reading the catalogue (#2208)
                                             "treatments": cart.get("treatments") or []}
        snapshot = _insurance_snapshot(cart, payload.insurance_policy_id)
        if snapshot:
            stored_payload["insurance_snapshot"] = snapshot  # so a resume can tell that the cover moved
        row = HeldInvoice(
            branch_id=payload.branch_id,
            shift_id=drawer.id if drawer else None,
            register_id=drawer.register_id if drawer else None,
            customer_id=payload.customer_id,
            customer_name=customer_name,
            note=(payload.notes or "").strip()[:255],
            payload=json.dumps(stored_payload, ensure_ascii=False),
            item_count=sum(int(i.quantity) for i in payload.items),
            estimated_total=money_for_column(HeldInvoice.estimated_total, cart["total"]),
            status="held",
            created_by=user.id,
            created_at=now,
            expires_at=now + timedelta(hours=_ttl_hours(db)),
        )
        db.add(row)
        db.flush()
        log_audit(db, "HELD_INVOICE_HELD", "held_invoice", str(row.id),
                  f"{row.item_count} items, {row.estimated_total:.2f} EGP parked at the till", user=user)
        db.commit()
        db.refresh(row)
        return held_out(db, row, cart)


def list_held(db: Session, user: User, branch_id: Optional[int] = None, shift_id: Optional[int] = None) -> dict:
    """The carts waiting at the tills: the user's branch, or every branch for the owner."""
    _require_staff(user)
    expire_stale(db, branch_id)
    q = db.query(HeldInvoice).filter(HeldInvoice.status == "held")
    if branch_id:
        q = q.filter(HeldInvoice.branch_id == branch_id)
    elif not is_owner(user):
        q = q.filter(HeldInvoice.branch_id == user.branch_id)
    if shift_id:
        q = q.filter(HeldInvoice.shift_id == shift_id)
    rows = q.order_by(HeldInvoice.created_at.desc(), HeldInvoice.id.desc()).limit(LIST_LIMIT).all()
    # one rate for the page: the marker on a row costs no catalogue read (#1722)
    tax_rate_now = _settings_tax_rate(db)
    return {"count": len(rows), "held_invoices": [held_out(db, row, tax_rate_now=tax_rate_now) for row in rows]}


def _load(db: Session, held_id: int, user: User) -> HeldInvoice:
    row = db.get(HeldInvoice, held_id)
    if not row:
        raise ApiError(404, "held_invoice_not_found", "This held invoice is not here.")
    if not in_own_branch(user, row.branch_id):
        raise ApiError(403, "branch_forbidden", "This held invoice belongs to another branch.")
    return row


def _policy_notice(db: Session, payload) -> dict | None:
    """A parked cart whose insurance is gone or dead: the policy is dropped from the cart and named in both languages.

    Dropping it here is what keeps the sale that follows from asking for a policy that cannot pay, and the notice is
    blocking because a pharmacist who misses a toast charges an insured patient the full price without meaning to.
    """
    policy_id = getattr(payload, "insurance_policy_id", None)
    if not policy_id:
        return None
    policy = db.get(CustomerPolicy, policy_id)
    company = db.get(InsuranceCompany, policy.company_id) if policy is not None else None
    if policy is not None and policy.is_active and company is not None and company.is_active:
        return None
    name_en = (company.name_en if company is not None else "") or ""
    name_ar = (company.name_ar if company is not None else "") or ""
    payload.insurance_policy_id = None  # full price, and the sale must not carry a policy that is not active
    return {
        "code": "held_insurance_inactive", "blocking": True,
        "company_name_en": name_en, "company_name_ar": name_ar,
        "message_ar": f"التأمين مش سارٍ ({name_ar or name_en}): الفاتورة هتتحسب بالسعر الكامل. اختار بوليصة تانية أو أكّد السعر الكامل.",
        "message_en": f"The insurance is not active ({name_en}): this invoice is charged at full price. "
                      f"Pick another policy or confirm the full price.",
    }


def _customer_notice(db: Session, payload) -> dict | None:
    """A parked cart whose customer was deactivated: the till has to confirm before selling to them again."""
    customer_id = getattr(payload, "customer_id", None)
    customer = db.get(Customer, customer_id) if customer_id else None
    if customer is None or customer.is_active:
        return None
    return {
        "code": "held_customer_inactive", "blocking": True,
        "customer_name_en": customer.name_en or "", "customer_name_ar": customer.name_ar or "",
        "message_ar": f"العميل {customer.name_ar or customer.name_en} موقوف. أكّد إنك عايز تكمّل عليه أو اختار عميل تاني.",
        "message_en": f"The customer {customer.name_en} is deactivated. Confirm that you want to sell to them, "
                      f"or pick another customer.",
    }


def _resume_notices(db: Session, payload) -> list[dict]:
    """What changed around this cart while it waited, in the till's two languages.

    A cart is parked with the customer and the insurance it had at the time, and either can be gone by the time it
    comes back. A dead policy is dropped from the cart here, so the sale that follows cannot ask for it, and the drop
    is named: the till has to acknowledge it before it can submit.
    """
    notices: list[dict] = [n for n in (_policy_notice(db, payload), _customer_notice(db, payload)) if n is not None]
    return notices


def open_drawer_for_resume(db: Session, held_id: int, user: User) -> None:
    """Refuse a resume that has no open drawer: the sale that follows needs one, so the resume needs one too.

    Uses the same row lock a sale takes, so a drawer close cannot slip in between the check and the sale."""
    row = db.get(HeldInvoice, held_id)
    if row is not None and in_own_branch(user, row.branch_id):
        try:
            open_shift_for(db, row.branch_id, user, lock=True)  # the same row lock a sale takes, so a close cannot slip in
        except ApiError as exc:
            if exc.code == "shift_required":
                raise ApiError(409, "shift_required", "Open a shift for this branch before resuming a held invoice.")
            raise


def resume(db: Session, held_id: int, user: User) -> dict:
    """Hand the cart back to the till at today's prices, with the lines that moved named."""
    _require_staff(user)
    row = _load(db, held_id, user)
    if _expire_row(db, row):
        db.commit()
    if row.status != "held":
        raise ApiError(409, "held_invoice_decided",
                       f"هذه الفاتورة المعلقة لم تعد معلقة ({row.status}). (This held invoice is {row.status}, not held any more.)")
    stored = json.loads(row.payload or "{}")
    snapshot = stored.pop("insurance_snapshot", None)  # what the cover was at the park, never part of the sale
    parked_estimate = stored.pop("parked_estimate", None) or {}
    settings = get_settings_dict(db)
    from app.schemas import SaleCreate  # local: the schema package imports models at module load

    payload = SaleCreate(**stored)
    notices = _resume_notices(db, payload)  # a dead policy is dropped here, before the cart is priced
    cart = _price_cart(db, row.branch_id, payload, settings.get("pricing_policy", "default_price"))
    cover = _cover_notice(snapshot, cart)  # the cover moved: named on the till, the sale itself still stands
    if cover:
        notices.append(cover)
    moved = _total_moved_notice(parked_estimate, D(row.estimated_total or 0), cart)
    if moved:
        notices.append(moved)
    gone = [line for line in cart["lines"] if line.get("missing")]
    if gone:
        # name the line and say what to do with the cart: the held invoice can never resume while that medicine is
        # off the catalogue, and a pharmacist staring at the error has no way to know the drawer has to be cleared
        named = ", ".join((line.get("name_en") or line.get("name_ar") or "").strip() or f"#{line.get('medicine_id')}"
                          for line in gone)
        raise ApiError(409, "held_invoice_line_gone",
                       f"أحد الأدوية في الفاتورة المعلقة لم يعد متاحًا: {named}. احذف الفاتورة المعلقة وأعد تسجيلها بالصنف اللي بتصرفه. "
                       f"(A medicine on this held invoice is no longer sold: {named}. "
                       f"Discard the held invoice and ring it again with what you are dispensing.)")

    price_changes = []
    for line, stored_item in zip(cart["lines"], stored.get("items") or []):
        old = money_round(D(stored_item.get("unit_price") or 0))
        if old > 0 and old != money_round(D(line["unit_price"])):
            price_changes.append({"medicine_id": line["medicine_id"], "name_en": line["name_en"],
                                  "name_ar": line["name_ar"], "old_unit_price": money_float(old),
                                  "new_unit_price": line["unit_price"]})
    # the cart goes back to the screen priced at today's catalogue, so completing it is not refused as a price change
    for item, line in zip(payload.items, cart["lines"]):
        item.unit_price = line["unit_price"]
    if (payload.payment_method or "").lower() == "credit":
        # a credit cart keeps what the customer paid up front: handing it back "fully paid" would wipe the debt
        payload.amount_paid = money_float(D(stored.get("amount_paid") or 0))
    else:
        payload.amount_paid = cart["customer_share"]  # what the customer owes after the insurer's share
    payload.payments = None
    # a credit cart whose bill no longer fits the customer's limit: the sale will refuse it, so the till is told now
    customer = db.get(Customer, payload.customer_id) if getattr(payload, "customer_id", None) else None
    if (customer is not None and (payload.payment_method or "").lower() == "credit" and customer.credit_limit is not None):
        unpaid = D(cart["customer_share"]) - D(payload.amount_paid or 0)
        if unpaid > 0 and D(customer.debt_balance) + unpaid > D(customer.credit_limit):
            notices.append({
                "code": "held_credit_limit_exceeded", "blocking": True,
                "message_ar": f"البيع الآجل ده هيعدّي حد الائتمان بتاع العميل (الحد {money_float(D(customer.credit_limit)):.2f} جنيه؛ "
                              f"الدين الحالي {money_float(D(customer.debt_balance)):.2f} جنيه). اختار طريقة دفع تانية أو أكّد.",
                "message_en": f"This credit sale exceeds the customer's credit limit ({money_float(D(customer.credit_limit)):.2f} EGP; "
                              f"current debt {money_float(D(customer.debt_balance)):.2f} EGP). Pick another payment method or confirm.",
            })

    with WRITE_LOCK:
        # Conditional UPDATE: this session read the row as 'held' before pricing, but another till may have
        # resumed or discarded it in between. Only the first decision lands; the loser is refused, so the
        # same cart can never be handed to two tills to sell twice.
        res = db.execute(
            update(HeldInvoice)
            .where(HeldInvoice.id == held_id, HeldInvoice.status == "held")
            .values(status="resumed", resumed_at=clock.now(), resumed_by=user.id)
        )
        if res.rowcount != 1:
            db.rollback()
            raise ApiError(409, "held_invoice_decided",
                         "هذه الفاتورة المعلقة لم تعد معلقة. (This held invoice was already decided by another till.)")
        log_audit(db, "HELD_INVOICE_RESUMED", "held_invoice", str(row.id),
                  f"{row.item_count} items resumed at {cart['total']:.2f} EGP"
                  + (f", {len(price_changes)} line(s) re-priced" if price_changes else "")
                  + (", " + ", ".join(n["code"] for n in notices) if notices else ""), user=user)
        db.commit()
        db.refresh(row)
    return {"held_invoice": held_out(db, row, cart), "sale_payload": payload.model_dump(mode="json"),
            "estimate": cart, "price_changes": price_changes, "stock": cart["stock"],
            # anything that moved under the cart: the till shows each one and will not submit until it is acknowledged
            # only a change that can cost the patient money by accident gates the till; a named re-price does not
            "notices": notices, "needs_ack": any(n.get("blocking", True) for n in notices)}


def discard(db: Session, held_id: int, reason: str, user: User) -> dict:
    """Throw the cart away, with the reason the owner can read later."""
    _require_staff(user)
    row = _load(db, held_id, user)
    if _expire_row(db, row):
        db.commit()
    if row.status != "held":
        raise ApiError(409, "held_invoice_decided",
                       f"هذه الفاتورة المعلقة لم تعد معلقة ({row.status}). (This held invoice is {row.status}, not held any more.)")
    with WRITE_LOCK:
        # Same conditional UPDATE as resume: the first decision wins, the stale one is refused.
        res = db.execute(
            update(HeldInvoice)
            .where(HeldInvoice.id == held_id, HeldInvoice.status == "held")
            .values(status="discarded", discarded_at=clock.now(), discarded_by=user.id,
                    discard_reason=(reason or "").strip()[:255])
        )
        if res.rowcount != 1:
            db.rollback()
            raise ApiError(409, "held_invoice_decided",
                           "هذه الفاتورة المعلقة لم تعد معلقة. (This held invoice was already decided by another till.)")
        log_audit(db, "HELD_INVOICE_DISCARDED", "held_invoice", str(row.id),
                  f"{row.item_count} items discarded: {(reason or '').strip()[:255]}", user=user, severity="warning")
        db.commit()
        db.refresh(row)
        return held_out(db, row)
