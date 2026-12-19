"""Customers and delivery drivers (rules, queries, transactions; HTTP routes are in `api/customers_api.py`)."""
import re
import zlib
from typing import Optional


from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from decimal import Decimal
from app.core.concurrency import PRECONDITION_DETAIL, advisory_write_lock, if_match_ok, make_etag
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import has_role, is_owner
from app.core.security import log_audit
from app.models import Customer, CustomerPayment, CustomerPolicy, Driver, PartyOpeningBalance, Sale, SaleReturn, User
from app.modules.customers.customers_schemas import DriverIn
from app.modules.purchasing.suppliers_service import row_with_etag
from app.schemas import CustomerCreate, CustomerUpdate
from app.shared.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.shared.search import (escape_like, fold_arabic, fold_arabic_column, normalize_query, phone_digits_column,
                               phone_key, phone_like_patterns)
from app.shared.services import D, money_float

# debt_balance is left out of the customer tag: sales and payments move it all day and would raise false conflicts.
_CUSTOMER_EDITABLE = ("name_en", "name_ar", "phone", "email", "address", "allergies", "chronic_conditions", "notes", "next_refill_date", "credit_limit")


def customer_etag(c) -> str:
    return make_etag(c, _CUSTOMER_EDITABLE)


def recent_customers(db: Session, current_user: User, limit: int = 8) -> list:
    """The customers who bought most recently, for the POS 'recent customers' strip. Same visibility as the
    customers list; returns only the light shape the POS picker needs. Scoped to the user's branch when they have one."""
    if not has_role(current_user, "admin", "pharmacist", "cashier"):
        raise ApiError(403, "customer_list_forbidden", "Your role cannot see the customers list.")
    limit = max(1, min(limit, 20))
    # max(id), not max(created_at): ids are monotonic and never tie, while created_at can tie at second precision
    q = db.query(Sale.customer_id, func.max(Sale.id).label("last_sale_id")).filter(Sale.status == "completed", Sale.customer_id.isnot(None))
    if current_user.branch_id:
        q = q.filter(Sale.branch_id == current_user.branch_id)
    rows = q.group_by(Sale.customer_id).order_by(func.max(Sale.id).desc()).limit(limit).all()
    ids = [r[0] for r in rows]
    if not ids:
        return []
    customers = {c.id: c for c in db.query(Customer).filter(Customer.id.in_(ids), Customer.is_active == True).all()}  # noqa: E712
    return [
        {"id": c.id, "code": str(c.id), "name_en": c.name_en, "name_ar": c.name_ar, "phone": c.phone, "address": c.address}
        for c in (customers[i] for i in ids if i in customers)
    ]


def _customer_search_conditions(term: str) -> list:
    """SQL conditions matching `term` on name in either spelling, phone in any spelling, address, and customer code."""
    like = f"%{escape_like(term)}%"
    like_ar = f"%{escape_like(fold_arabic(term))}%"  # Arabic spellings are compared folded (أ/ا, ة/ه, ى/ي, tashkeel)
    conds = [Customer.name_en.ilike(like, escape="\\"), Customer.phone.ilike(like, escape="\\"),
             fold_arabic_column(Customer.name_ar).ilike(like_ar, escape="\\"), fold_arabic_column(Customer.address).ilike(like_ar, escape="\\")]
    # The same number typed any other way: without the spaces it was saved with, with +20, without the
    # leading zero, or on an Arabic keyboard. Without this the pharmacist searching "01005551234" sees
    # no customers and then cannot add the person either (the number is already on file).
    key = phone_key(term)
    if len(key) >= 7:  # a full number, any spelling: one indexed equality instead of a scan of the pattern matches
        conds.append(Customer.phone_key == key)
    phone_patterns = phone_like_patterns(term)
    if phone_patterns:
        digits_col = phone_digits_column(Customer.phone)
        conds += [digits_col.like(p, escape="\\") for p in phone_patterns]
    # Customer code = sequential number (the id: 1, 2, 3...): searching "7" finds customer #7 exactly
    m_code = re.match(r"^\s*#?0*(\d+)\s*$", term, re.I)
    if m_code and len(m_code.group(1)) <= 9:
        conds.append(Customer.id == int(m_code.group(1)))
    return conds


def _customer_page(db: Session, search: str, limit: int, offset: int) -> list:
    """One page of active customers matching `search`, name order with the id as tie-breaker."""
    q = db.query(Customer).filter(Customer.is_active == True)
    term = normalize_query(search)
    if term:
        q = q.filter(or_(*_customer_search_conditions(term)))
    # id as the tie-breaker keeps pages stable when two customers share a name
    return q.order_by(Customer.name_en.asc(), Customer.id.asc()).offset(offset).limit(limit).all()


def _customer_sale_stats(db: Session, ids: list) -> tuple[dict, dict]:
    """Orders and spend per customer id, one grouped query per chunk instead of a count+sum per customer."""
    totals = {}
    refunds = {}
    for i in range(0, len(ids), 500):  # chunks keep the IN list under SQLite's bind-variable limit
        chunk = ids[i:i + 500]
        for cid, n, t in (
            db.query(Sale.customer_id, func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0))
            .filter(Sale.customer_id.in_(chunk), Sale.status == "completed")
            .group_by(Sale.customer_id)
            .all()
        ):
            totals[cid] = (n, t)
        # what the customer spent is what the pharmacy kept: money handed back on a partial return comes off it,
        # the same net-of-refunds figure the dashboard and the reports use
        for cid, r in (
            db.query(Sale.customer_id, func.coalesce(func.sum(SaleReturn.refund_amount), 0.0))
            .join(SaleReturn, SaleReturn.sale_id == Sale.id)
            .filter(Sale.customer_id.in_(chunk), Sale.status == "completed")
            .group_by(Sale.customer_id)
            .all()
        ):
            refunds[cid] = r
    return totals, refunds


def _customer_row(c, stats, refunded, can_view_clinical: bool) -> dict:
    """One customer as the list shows them: clinical fields hidden for a role that may not read them."""
    return {
        "id": c.id,
        "etag": customer_etag(c),
        "code": str(c.id),
        "name_en": c.name_en,
        "name_ar": c.name_ar,
        "phone": c.phone,
        "email": c.email,
        "address": c.address,
        "allergies": c.allergies if can_view_clinical else "Restricted (Pharmacist/Admin)",
        "chronic_conditions": c.chronic_conditions if can_view_clinical else "Restricted (Pharmacist/Admin)",
        "notes": c.notes if can_view_clinical else "",
        "loyalty_points": c.loyalty_points,
        "debt_balance": money_float(D(c.debt_balance)),
        "credit_limit": money_float(D(c.credit_limit)) if c.credit_limit is not None else None,
        "next_refill_date": c.next_refill_date.isoformat() if c.next_refill_date else None,
        "total_orders": int(stats[0] or 0),
        "total_spent": money_float(max(Decimal("0"), D(stats[1] or 0) - D(refunded or 0))),
    }


def list_customers(db: Session, current_user: User, search: str, limit: Optional[int], offset: int) -> list:
    """limit=None returns the whole list, which the POS picker filters client side."""
    if not has_role(current_user, "admin", "pharmacist", "cashier"):
        raise ApiError(403, "customer_list_forbidden", "Your role cannot see the customers list.")

    # A request with no limit must not return the entire catalogue: it would OOM the server
    # and the client. Default to DEFAULT_LIMIT; the caller can pass limit up to the documented cap of MAX_LIMIT.
    if limit is None:
        limit = DEFAULT_LIMIT
    if limit < 1 or limit > MAX_LIMIT:
        raise ApiError(400, "limit_out_of_range", f"limit must be between 1 and {MAX_LIMIT}.")
    customers = _customer_page(db, search, limit, offset)
    can_view_clinical = has_role(current_user, "admin", "pharmacist")
    totals, refunds = _customer_sale_stats(db, [c.id for c in customers])
    return [_customer_row(c, totals.get(c.id, (0, 0)), refunds.get(c.id, 0), can_view_clinical) for c in customers]


def get_customer(db: Session, current_user: User, customer_id: int) -> dict:
    """One customer by id, in the shape the list returns, or 404.

    Same visibility as the list: the roles that may read the customers list, and the clinical fields only for
    the roles that may see them. A card that was set inactive is not listed, so it is not readable here either.
    """
    if not has_role(current_user, "admin", "pharmacist", "cashier"):
        raise ApiError(403, "customer_list_forbidden", "Your role cannot see the customers list.")
    c = db.query(Customer).filter(Customer.id == customer_id, Customer.is_active == True).first()  # noqa: E712
    if not c:
        raise ApiError(404, "customer_not_found", "Customer not found.")
    totals, refunds = _customer_sale_stats(db, [c.id])
    can_view_clinical = has_role(current_user, "admin", "pharmacist")
    return _customer_row(c, totals.get(c.id, (0, 0)), refunds.get(c.id, 0), can_view_clinical)


_PHONE_RE = re.compile(r"[\d+\-\s()]{4,40}")


def _clean_name(value: Optional[str]) -> str:
    name = (value or "").strip()
    if not name:
        raise ApiError(400, "customer_name_required", "Customer name cannot be empty.")
    return name


def _clean_phone(value: Optional[str]) -> str:
    """Digits (Arabic-Indic or Latin), spaces, + - ( ) only. The stored value is trimmed, so the unique check sees what is stored."""
    phone = (value or "").strip()
    if not _PHONE_RE.fullmatch(phone):
        raise ApiError(400, "customer_phone_invalid", "Phone must be 4 to 40 characters: digits, spaces, + - ( ).")
    return phone


def _phone_owner(db: Session, phone: str, own_id: Optional[int] = None) -> Optional[Customer]:
    """The customer already on file under this number, if any.

    Not a refusal: one family often gives the pharmacy a single line (a father and his son), so the caller
    tells the pharmacist who already has it and lets them decide. The lookup is the indexed phone_key, not a
    scan of every customer."""
    key = phone_key(phone)
    if not key:
        return None
    # NULL is_active is an old row that predates the flag: it is a customer, not a deleted one, so the number
    # on it must still be found (a card the check cannot see is a duplicate the pharmacist creates by accident).
    q = db.query(Customer).filter(Customer.phone_key == key,
                                  or_(Customer.is_active == True, Customer.is_active.is_(None)))  # noqa: E712
    if own_id is not None:
        q = q.filter(Customer.id != own_id)
    return q.order_by(Customer.id).first()


def _phone_taken(db: Session, phone: str, own_id: Optional[int] = None) -> bool:
    return _phone_owner(db, phone, own_id) is not None


def _shared_phone_error(owner: Customer) -> ApiError:
    """The warning names the customer and nothing else: the row id means nothing to a pharmacist, and on screen
    it reads like a customer number."""
    name = owner.name_en or owner.name_ar or ""
    return ApiError(409, "customer_phone_shared", f"This number is already on file for {name}.".replace("  ", " "))


def _clean_address(value: Optional[str], min_len: int = 2) -> str:
    addr = (value or "").strip()
    if len(addr) < min_len:
        raise ApiError(400, "customer_address_required", "Customer address cannot be empty.")
    return addr


def _phone_lock_key(key: str) -> int:
    """A lock per phone number, so the phone check and the insert cannot be interleaved by another till.

    A lock and not a unique constraint: `Customer.phone` is deliberately not unique, because one family often gives
    the pharmacy one line (see the comment on the column). The lock serialises the check; it does not forbid the
    value, so a father and his son can still share a number when the pharmacist says so.
    """
    return zlib.crc32(f"customer_phone:{key}".encode()) & 0x7FFFFFFF


def create_customer(db: Session, current_user: User, payload: CustomerCreate):
    if not has_role(current_user, "admin", "pharmacist", "cashier"):
        raise ApiError(403, "customer_create_forbidden", "Your role cannot add customers.")
    data = payload.model_dump()
    # the limit is the owner's to set, on this path as on the update path (#1713): the create call used to drop the
    # field in silence, so the customer sold on unlimited credit while the caller believed it was capped
    if data.get("credit_limit") is not None and not is_owner(current_user):
        raise ApiError(403, "credit_limit_owner_only", "بس المالك يقدر يحدد حد الائتمان بتاع العميل. (Only the owner may set a customer credit limit.)")
    data["name_en"] = _clean_name(data["name_en"])
    data["phone"] = _clean_phone(data["phone"])
    data["address"] = _clean_address(data["address"])
    data.pop("allow_shared_phone", None)
    # The check and the insert are one step (#2413). Measured before this lock: two tills creating the same number at
    # the same moment both returned 200 and wrote two rows, while the same request a second later was refused - the
    # refusal was real but the race walked past it. No IntegrityError to catch here: the column is not unique by
    # design, so nothing would raise.
    with advisory_write_lock(db, _phone_lock_key(phone_key(data["phone"]))):
        owner = _phone_owner(db, data["phone"])
        if owner and not payload.allow_shared_phone:
            # the pharmacist is told who already has the number and decides: open that customer, or add this one anyway
            raise _shared_phone_error(owner)
        cust = Customer(**data)
        db.add(cust)
        db.flush()
        log_audit(db, "CUSTOMER_CREATED", "customer", str(cust.id), f"Created customer {cust.name_en}", user=current_user)
        db.commit()
        db.refresh(cust)
    # same shape as an update (etag included), so a client can If-Match the row it just created without a GET
    return row_with_etag(cust, customer_etag(cust))


def update_customer(db: Session, current_user: User, customer_id: int, payload: CustomerUpdate, if_match: Optional[str]) -> dict:
    if not has_role(current_user, "admin", "pharmacist", "cashier"):
        raise ApiError(403, "customer_update_forbidden", "Your role cannot edit customers.")
    with WRITE_LOCK:
        return _update_customer_locked(customer_id, payload, db, current_user, if_match)


def _update_customer_locked(customer_id, payload, db, current_user, if_match):
    cust = db.query(Customer).filter(Customer.id == customer_id).with_for_update().first()
    if not cust:
        raise ApiError(404, "customer_not_found", "Customer not found.")
    if not if_match_ok(if_match, customer_etag(cust)):
        raise ApiError(412, "customer_changed_elsewhere", PRECONDITION_DETAIL)
    data = payload.model_dump(exclude_unset=True)
    # a null is "not sent" for the debt and "empty" for the free text; only the credit limit and the refill date mean something when null
    if data.get("debt_balance", 0) is None:
        data.pop("debt_balance")
    for k in ("name_ar", "email", "allergies", "chronic_conditions", "notes"):
        if k in data and data[k] is None:
            data[k] = ""
    if not has_role(current_user, "admin", "pharmacist"):
        if "debt_balance" in data:
            raise ApiError(403, "customer_debt_forbidden", "Only administrators or pharmacists can modify customer debt balances.")
        data.pop("allergies", None)
        data.pop("chronic_conditions", None)
        data.pop("notes", None)
    if "credit_limit" in data and not is_owner(current_user):
        raise ApiError(403, "credit_limit_owner_only", "بس المالك يقدر يحدد حد الائتمان بتاع العميل. (Only the owner may set a customer credit limit.)")
    if "name_en" in data:
        data["name_en"] = _clean_name(data["name_en"])
    allow_shared = bool(data.pop("allow_shared_phone", False))
    if "phone" in data:
        data["phone"] = _clean_phone(data["phone"])
        owner = _phone_owner(db, data["phone"], cust.id)
        if owner and not allow_shared:
            raise _shared_phone_error(owner)
    if "address" in data and data["address"] is not None:
        data["address"] = _clean_address(data["address"], 1)
    old_debt = D(cust.debt_balance)
    old_limit = D(cust.credit_limit) if cust.credit_limit is not None else None
    for k, v in data.items():
        setattr(cust, k, v)
    # a hand edit of the debt is money moved without a sale or a payment behind it, so the audit keeps both figures
    detail = f"Updated fields: {', '.join(data.keys())}"
    debt_changed = "debt_balance" in data and D(cust.debt_balance) != old_debt
    if debt_changed:
        others = ", ".join(k for k in data if k != "debt_balance")
        detail = (f"Debt balance changed by hand: {money_float(old_debt):.2f} -> {money_float(D(cust.debt_balance)):.2f} EGP"
                  + (f" (other fields: {others})" if others else ""))
    new_limit = D(cust.credit_limit) if cust.credit_limit is not None else None
    limit_changed = "credit_limit" in data and new_limit != old_limit
    if limit_changed:
        fmt = lambda v: "unlimited" if v is None else f"{money_float(v):.2f} EGP"
        detail += f" Credit limit changed: {fmt(old_limit)} -> {fmt(new_limit)}."
    log_audit(db, "CUSTOMER_UPDATED", "customer", str(cust.id), detail, user=current_user,
              severity="warning" if (debt_changed or limit_changed) else "info")
    db.commit()
    db.refresh(cust)
    return row_with_etag(cust, customer_etag(cust))


_HISTORY_HOLDS = ("invoices, payments or an insurance policy on file")


def _has_history(db: Session, customer_id: int) -> bool:
    """Anything that makes this card a real account rather than a duplicate: an invoice, a payment, an
    insurance policy, or the opening balance the shop entered for the person."""
    if db.query(Sale.id).filter(Sale.customer_id == customer_id).first():
        return True
    if db.query(CustomerPayment.id).filter(CustomerPayment.customer_id == customer_id).first():
        return True
    if db.query(CustomerPolicy.id).filter(CustomerPolicy.customer_id == customer_id).first():
        return True
    # a return that settled part of the balance: the document that explains the card
    if db.query(SaleReturn.id).filter(SaleReturn.customer_id == customer_id).first():
        return True
    return db.query(PartyOpeningBalance.id).filter_by(kind="customer", party_id=customer_id).first() is not None


_INACTIVE_DETAIL = f"This customer has {_HISTORY_HOLDS}; the card was set inactive instead of deleted."


def delete_customer(db: Session, current_user: User, customer_id: int, if_match: Optional[str]) -> dict:
    """Remove a duplicate card; a card that holds anything real is set inactive instead.

    A pharmacy ends up with the same person twice - a mistyped number, an import, a cashier in a hurry - and
    without a way to clear the duplicate the person's debt and history stay split between two cards for good.
    A card with an invoice, a payment, a policy, an opening balance or money owed is not a duplicate: it is an
    account the pharmacy reports on. It is never deleted, not even here - it is set inactive, which takes it
    out of the customers list and leaves every invoice it holds readable. Both outcomes answer 200; `status`
    says which one happened, and the detail says why."""
    if not has_role(current_user, "admin", "pharmacist"):
        raise ApiError(403, "customer_delete_forbidden", "Your role cannot delete customers.")
    with WRITE_LOCK:
        cust = db.query(Customer).filter(Customer.id == customer_id).with_for_update().first()
        if not cust:
            raise ApiError(404, "customer_not_found", "Customer not found.")
        if not if_match_ok(if_match, customer_etag(cust)):
            raise ApiError(412, "customer_changed_elsewhere", PRECONDITION_DETAIL)
        name = cust.name_en or cust.name_ar or str(customer_id)
        if D(cust.debt_balance) != 0 or _has_history(db, customer_id):
            cust.is_active = False
            log_audit(db, "CUSTOMER_DEACTIVATED", "customer", str(customer_id),
                      f"Deactivated customer {name} instead of deleting a card with history", user=current_user)
            db.commit()
            return {"status": "inactive", "id": customer_id, "detail": _INACTIVE_DETAIL}
        log_audit(db, "CUSTOMER_DELETED", "customer", str(customer_id), f"Deleted customer {name}", user=current_user)
        db.delete(cust)
        db.commit()
    return {"status": "deleted", "id": customer_id}


def customer_purchases(db: Session, current_user: User, customer_id: int) -> list:
    """Purchase history lists the medicines a person bought, so the delivery role (who only needs a name, phone and address) does not get it."""
    if not has_role(current_user, "admin", "pharmacist", "cashier"):
        raise ApiError(403, "customer_history_forbidden", "Your role cannot see customer purchase history.")
    if not db.query(Customer.id).filter(Customer.id == customer_id).first():
        raise ApiError(404, "customer_not_found", "Customer not found.")
    sales = (
        db.query(Sale)
        .options(joinedload(Sale.items))
        .filter(Sale.customer_id == customer_id)
        .order_by(Sale.created_at.desc())
        .limit(30)
        .all()
    )
    return [
        {
            "id": s.id,
            "invoice_number": s.invoice_number,
            "total_amount": s.total_amount,
            "payment_method": s.payment_method,
            "status": s.status,
            "created_at": s.created_at.isoformat(),
            "items": [
                {
                    "medicine_id": i.medicine_id,
                    "name_en": i.medicine_name_en,
                    "name_ar": i.medicine_name_ar,
                    "quantity": i.quantity,
                    "unit": i.unit,
                    "unit_price": i.unit_price,
                    "line_total": i.line_total,
                }
                for i in s.items
            ],
        }
        for s in sales
    ]


def _driver_out(d: Driver) -> dict:
    return {"id": d.id, "name": d.name, "phone": d.phone or "", "is_active": bool(d.is_active)}


def _staff_name(u: User) -> str:
    """The name a driver row carries: Arabic first, then English, trimmed to the column."""
    return ((u.full_name_ar or "").strip() or (u.full_name_en or "").strip())[:140]


def _matching_driver(drivers: list, phone: str, u: User, name: str):
    """The driver row this staff member already has: the same phone first, else any spelling of his name - both name
    columns, trimmed and lowercased."""
    keys = {(u.full_name_ar or "").strip().lower(), (u.full_name_en or "").strip().lower(), name.lower()} - {""}
    return next((d for d in drivers
                 if (phone and (d.phone or "").strip() == phone) or (d.name or "").strip().lower() in keys), None)


def _link_staff_to_driver(match: Driver, u: User) -> bool:
    """Give the driver row the login it is missing so the driver sees his own queue - never stealing another user's
    link - and take a deactivated staff member's driver down with him. Returns True when a row changed."""
    changed = False
    if match.user_id is None:
        match.user_id = u.id
        changed = True
    if not u.is_active and match.is_active:
        match.is_active = False
        changed = True
    return changed


def _sync_delivery_staff(db: Session) -> None:
    """Delivery-role staff (Staff page) are also POS drivers: give each active one a driver row, matched by phone then name.
    A staff member who is deactivated also deactivates the matching driver. No schema change."""
    staff = db.query(User).filter(User.role == "delivery").all()
    if not staff:
        return
    drivers = db.query(Driver).all()
    changed = False
    for u in staff:
        name = _staff_name(u)
        phone = (u.phone or "").strip()[:40]
        match = _matching_driver(drivers, phone, u, name)
        if match:
            if _link_staff_to_driver(match, u):
                changed = True
        elif u.is_active and len(name) >= 2:
            d = Driver(name=name, phone=phone, is_active=True, user_id=u.id)
            db.add(d)
            drivers.append(d)
            changed = True
    if changed:
        db.commit()


def sync_drivers(db: Session, current_user: User) -> list:
    """Explicit refresh of the driver rows from the delivery staff. Kept off the GET so a read never writes."""
    if not has_role(current_user, "admin", "pharmacist", "cashier"):  # the POS screen refreshes drivers on load, so the cashier needs it; delivery staff do not
        raise ApiError(403, "driver_forbidden", "Only administrators, pharmacists or cashiers can refresh drivers.")
    _sync_delivery_staff(db)
    return list_drivers(db)


def list_drivers(db: Session) -> list:
    return [_driver_out(d) for d in db.query(Driver).order_by(Driver.is_active.desc(), Driver.name.asc()).all()]


def create_driver(db: Session, current_user: User, payload: DriverIn) -> dict:
    if not has_role(current_user, "admin", "pharmacist"):
        raise ApiError(403, "driver_forbidden", "Only administrators or pharmacists can manage drivers.")
    name = (payload.name or "").strip()
    if len(name) < 2:
        raise ApiError(400, "driver_name_required", "اسم السائق مطلوب.")
    d = Driver(name=name[:140], phone=(payload.phone or "").strip()[:40], is_active=True)
    db.add(d)
    db.commit()
    db.refresh(d)
    log_audit(db, "DRIVER_CREATED", "driver", str(d.id), f"{d.name} {d.phone}", user=current_user)
    db.commit()
    return _driver_out(d)


def update_driver(db: Session, current_user: User, driver_id: int, payload: DriverIn) -> dict:
    if not has_role(current_user, "admin", "pharmacist"):
        raise ApiError(403, "driver_forbidden", "Only administrators or pharmacists can manage drivers.")
    d = db.query(Driver).filter(Driver.id == driver_id).first()
    if not d:
        raise ApiError(404, "driver_not_found", "Driver not found.")
    if payload.name is not None:
        # an explicit name is a request to change it: a blank or one-letter name is a 400, never a silent keep
        if len(payload.name.strip()) < 2:
            raise ApiError(400, "driver_name_required", "اسم السائق مطلوب.")
        d.name = payload.name.strip()[:140]
    if payload.phone is not None:
        d.phone = payload.phone.strip()[:40]
    if payload.is_active is not None:
        if payload.is_active is False and d.is_active:
            # the goods and the cash are with him: an inactive driver can no longer close his own run
            out = db.query(Sale.id).filter(Sale.driver_id == d.id, Sale.delivery_status == "out_for_delivery").first()
            if out:
                raise ApiError(409, "driver_has_orders_out", "السائق معاه طلبات خرجت للتوصيل. سجّلها الأول وبعدها وقّفه.")
        d.is_active = payload.is_active
    db.commit()
    db.refresh(d)
    log_audit(db, "DRIVER_UPDATED", "driver", str(d.id), f"{d.name} {d.phone} active={d.is_active}", user=current_user)
    db.commit()
    return _driver_out(d)

