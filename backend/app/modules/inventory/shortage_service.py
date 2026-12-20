"""Shortage Radar (سجل النواقص) and Chronic Patient Refill Radar + WhatsApp bridge (rules and queries; HTTP routes are in `api/shortages.py`)."""
from __future__ import annotations

import re
import urllib.parse
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.attribution import current_session_id
from app.core.errors import ApiError
from app.core.permissions import has_role, is_owner
from app.core.security import in_own_branch, log_audit
from app.models import Branch, Customer, Medicine, Sale, ShortageRequest, User
from app.modules.inventory.shortage_schemas import ShortageCreate, ShortageUpdate
from app.shared.search import escape_like, fold_arabic, fold_arabic_column, normalize_digits, normalize_query

SHORTAGE_ROLES = ("admin", "pharmacist", "assistant")
VALID_STATUSES = {"open", "ordered", "fulfilled", "cancelled"}


def whatsapp_url(phone: str, message: str) -> str:
    """Build a WhatsApp click-to-chat URL with Egyptian mobile normalization (01X -> 201X)."""
    cleaned = normalize_digits(phone or "").strip()
    digits = re.sub(r"\D", "", cleaned)
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    elif digits.startswith("01"):
        digits = "2" + digits
    if not digits:
        return ""
    return f"https://wa.me/{digits}?text={urllib.parse.quote(message or '')}"


def _resolve_branch_filter(current_user: User, branch_id: Optional[int]) -> Optional[int]:
    if is_owner(current_user.role):
        return branch_id
    if not current_user.branch_id:
        raise ApiError(403, "branch_unlinked", "Your account is not linked to a branch.")
    if branch_id is not None and branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")
    return current_user.branch_id


def _shortage_available_message(row: ShortageRequest) -> str:
    greeting = f"السلام عليكم أ/ {row.customer_name}" if (row.customer_name or "").strip() else "السلام عليكم"
    return (
        f"{greeting}، نحيطكم علماً بتوفر الصنف المطلوب ({row.item_name}) "
        "في الصيدلية الآن. يسعدنا تواصلكم لاستلامه."
    )


def _serialize_shortage(row: ShortageRequest) -> dict:
    return {
        "id": row.id,
        "branch_id": row.branch_id,
        "medicine_id": row.medicine_id,
        "item_name": row.item_name,
        "customer_name": row.customer_name or "",
        "customer_phone": row.customer_phone or "",
        "requested_qty": row.requested_qty,
        "notes": row.notes or "",
        "status": row.status or "open",
        "recorded_by": row.recorded_by,
        "session_id": row.session_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "fulfilled_at": row.fulfilled_at.isoformat() if row.fulfilled_at else None,
        "whatsapp_url": whatsapp_url(row.customer_phone or "", _shortage_available_message(row)),
    }


def _aggregate_top_demanded(db: Session, branch_id: Optional[int], limit: int = 10) -> list[dict]:
    q = db.query(ShortageRequest.item_name, ShortageRequest.requested_qty).filter(
        ShortageRequest.status == "open"
    )
    if branch_id is not None:
        q = q.filter(ShortageRequest.branch_id == branch_id)
    buckets: dict[str, dict] = {}
    for raw_name, qty in q.all():
        norm = normalize_query(raw_name).lower()
        if not norm:
            continue
        entry = buckets.get(norm)
        if entry is None:
            buckets[norm] = {
                "item_name": raw_name.strip(),
                "normalized_name": norm,
                "request_count": 1,
                "total_qty": int(qty or 1),
            }
        else:
            entry["request_count"] += 1
            entry["total_qty"] += int(qty or 1)
    ranked = sorted(
        buckets.values(),
        key=lambda x: (-x["total_qty"], -x["request_count"], x["normalized_name"]),
    )
    return ranked[:limit]


def list_shortages(db: Session, current_user: User, status: Optional[str], branch_id: Optional[int], search: str,
                   limit: int, offset: int) -> dict:
    eff_branch_id = _resolve_branch_filter(current_user, branch_id)

    q = db.query(ShortageRequest)
    if eff_branch_id is not None:
        q = q.filter(ShortageRequest.branch_id == eff_branch_id)
    if status:
        clean_status = status.strip().lower()
        if clean_status not in VALID_STATUSES:
            raise ApiError(400, "shortage_status_invalid", "Invalid shortage status filter.")
        q = q.filter(ShortageRequest.status == clean_status)

    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        like_ar = f"%{escape_like(fold_arabic(term))}%"
        q = q.filter(
            or_(
                ShortageRequest.item_name.ilike(like, escape="\\"),
                fold_arabic_column(ShortageRequest.item_name).ilike(like_ar, escape="\\"),
                fold_arabic_column(ShortageRequest.customer_name).ilike(like_ar, escape="\\"),
                ShortageRequest.customer_name.ilike(like, escape="\\"),
                ShortageRequest.customer_phone.ilike(like, escape="\\"),
                ShortageRequest.notes.ilike(like, escape="\\"),
            )
        )

    total = q.count()
    rows = (
        q.order_by(ShortageRequest.created_at.desc(), ShortageRequest.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {
        "items": [_serialize_shortage(r) for r in rows],
        "total": total,
        "top_demanded": _aggregate_top_demanded(db, eff_branch_id),
    }


def create_shortage(db: Session, current_user: User, payload: ShortageCreate) -> dict:
    eff_branch_id = payload.branch_id if payload.branch_id is not None else current_user.branch_id
    if not eff_branch_id:
        raise ApiError(400, "branch_required", "Choose a branch.")
    if not in_own_branch(current_user, eff_branch_id):
        raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")
    branch = db.query(Branch).filter(Branch.id == eff_branch_id).first()
    if not branch:
        raise ApiError(404, "branch_not_found", "Branch not found.")

    item_name = (payload.item_name or "").strip()
    if payload.medicine_id is not None:
        med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
        if not med:
            raise ApiError(404, "medicine_not_found", "Medicine not found.")
        if not item_name:
            item_name = (med.name_ar or med.name_en or "").strip()

    if not item_name:
        raise ApiError(400, "shortage_item_required", "Item name is required.")

    row = ShortageRequest(
        branch_id=eff_branch_id,
        medicine_id=payload.medicine_id,
        item_name=item_name[:160],
        customer_name=payload.customer_name.strip()[:140],
        customer_phone=payload.customer_phone.strip()[:40],
        requested_qty=payload.requested_qty,
        notes=payload.notes.strip()[:255],
        status="open",
        recorded_by=current_user.id,
        session_id=current_session_id(),
    )
    db.add(row)
    db.flush()
    log_audit(
        db,
        "SHORTAGE_LOGGED",
        "shortage_request",
        str(row.id),
        f"Shortage logged: {row.item_name} x{row.requested_qty}",
        user=current_user,
    )
    db.commit()
    db.refresh(row)
    return _serialize_shortage(row)


def update_shortage(db: Session, current_user: User, shortage_id: int, payload: ShortageUpdate) -> dict:
    row = db.query(ShortageRequest).filter(ShortageRequest.id == shortage_id).first()
    if not row:
        raise ApiError(404, "shortage_not_found", "Shortage request not found.")
    if not in_own_branch(current_user, row.branch_id):
        raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")

    if payload.status is not None:
        next_status = payload.status.strip().lower()
        if next_status not in VALID_STATUSES:
            raise ApiError(400, "shortage_status_invalid", "Invalid shortage status.")
        was_fulfilled = row.status == "fulfilled"
        row.status = next_status
        if next_status == "fulfilled":
            if not was_fulfilled or row.fulfilled_at is None:  # saving "fulfilled" again keeps the original time
                row.fulfilled_at = clock.now()
        else:
            row.fulfilled_at = None  # open, ordered or cancelled: it is not fulfilled

    if payload.notes is not None:
        row.notes = payload.notes.strip()[:255]
    if payload.requested_qty is not None:
        row.requested_qty = payload.requested_qty
    if payload.customer_name is not None:
        row.customer_name = payload.customer_name.strip()[:140]
    if payload.customer_phone is not None:
        row.customer_phone = payload.customer_phone.strip()[:40]

    log_audit(
        db,
        "SHORTAGE_UPDATED",
        "shortage_request",
        str(row.id),
        f"Shortage #{row.id} -> {row.status} ({row.item_name})",
        user=current_user,
    )
    db.commit()
    db.refresh(row)
    return _serialize_shortage(row)


_ARABIC_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def message_date(value) -> str:
    """A date as the patient reads it in Egypt: ٧/١٢/٢٠٢٦ (day/month/year, Arabic-Indic digits).

    The reminder is written for the customer and sent on WhatsApp, so it must not carry the stored
    2026-12-07 form that only the database uses."""
    if not value:
        return ""
    return f"{value.day}/{value.month}/{value.year}".translate(_ARABIC_DIGITS)


# The counted noun after a quantity, as Arabic changes its form: 1, 2, 3-10, 11+ (same rule as the
# frontend's arCountPhrase). A reminder that names the medicine without its pack cannot be prepared
# from the message, and «أموكسيل: 2» is a database row, not Arabic.
_UNIT_FORMS = {
    "box": {"one": "علبة", "two": "علبتين", "few": "علب", "many": "علبة"},
    "tablet": {"one": "قرص", "two": "قرصين", "few": "أقراص", "many": "قرص"},
}


def quantity_phrase(quantity, unit) -> str:
    """The pack a patient reads: علبة، علبتين، ٥ علب، ١٢ قرص. Empty when the line has no usable count."""
    try:
        n = int(quantity or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    forms = _UNIT_FORMS.get((unit or "box").strip().lower(), _UNIT_FORMS["box"])
    if n == 1:
        return forms["one"]
    if n == 2:
        return forms["two"]
    word = forms["few"] if n <= 10 else forms["many"]
    return f"{str(n).translate(_ARABIC_DIGITS)} {word}"


def _refill_reminder_message(cust: Customer, medicines: list[dict], today: Optional[date] = None) -> str:
    name = (cust.name_ar or cust.name_en or "").strip()
    due_str = message_date(cust.next_refill_date)
    med_lines = []
    for m in medicines[:3]:
        med_name = m.get("medicine_name_ar") or m.get("medicine_name_en")
        if not med_name:
            continue
        qty = quantity_phrase(m.get("quantity"), m.get("unit"))
        med_lines.append(f"{med_name} — {qty}" if qty else med_name)
    meds_part = f" ({'، '.join(med_lines)})" if med_lines else ""
    if cust.next_refill_date is not None and cust.next_refill_date < (today or clock.today()):
        # the date has already gone by: a "reminder of the appointment" for a past day reads as if the
        # pharmacy lost track of the patient, so the message says the refill is late instead
        return (
            f"السلام عليكم أ/ {name}، فات معاد إعادة صرف علاجكم الدوري{meds_part} "
            f"(كان المفروض بتاريخ {due_str}). نطمن عليكم، ولو محتاجين تجهيز الطلب إحنا في الصيدلية."
        )
    return (
        f"السلام عليكم أ/ {name}، نود تذكيركم بموعد إعادة صرف علاجكم الدوري{meds_part} "
        f"بتاريخ {due_str}. يسعدنا تجهيز الطلب لكم في الصيدلية."
    )


def _refill_customers(db: Session, cutoff: date) -> list[Customer]:
    """Active chronic patients whose refill date has arrived by the cutoff, soonest first."""
    return (
        db.query(Customer)
        .filter(
            Customer.is_active == True,  # noqa: E712
            Customer.next_refill_date.isnot(None),
            Customer.next_refill_date <= cutoff,
        )
        .order_by(Customer.next_refill_date.asc(), Customer.id.asc())
        .all()
    )


def _latest_sale_by_customer(db: Session, cust_ids: list[int], branch_id: Optional[int]) -> dict[int, Sale]:
    """The newest completed sale per customer, picked in SQL in batches of 500 ids.

    Loading every historical sale with its items just to keep the newest row grows without bound for
    chronic customers (row_number window, same pattern as the controlled register's running balance)."""
    latest: dict[int, Sale] = {}
    for i in range(0, len(cust_ids), 500):
        ranked = (
            db.query(
                Sale.id.label("sid"),
                func.row_number()
                .over(partition_by=Sale.customer_id, order_by=(Sale.created_at.desc(), Sale.id.desc()))
                .label("rn"),
            )
            .filter(
                Sale.customer_id.in_(cust_ids[i : i + 500]),
                Sale.status == "completed",
            )
        )
        if branch_id is not None:
            ranked = ranked.filter(Sale.branch_id == branch_id)
        sub = ranked.subquery()
        ids = [r[0] for r in db.query(sub.c.sid).filter(sub.c.rn == 1).all()]
        if ids:
            for s in db.query(Sale).options(joinedload(Sale.items)).filter(Sale.id.in_(ids)).all():
                if s.customer_id:
                    latest[s.customer_id] = s
    return latest


def _sale_medicines(sale: Optional[Sale]) -> list[dict]:
    """What the patient last took, as the reminder and the radar row both need it."""
    if not sale:
        return []
    return [
        {
            "medicine_id": it.medicine_id,
            "medicine_name_en": it.medicine_name_en,
            "medicine_name_ar": it.medicine_name_ar,
            "quantity": it.quantity,
            "unit": it.unit or "box",
        }
        for it in sale.items
    ]


def _refill_row(customer: Customer, sale: Optional[Sale], today: date, can_view_clinical: bool) -> dict:
    """One radar row: who is due, how late, what they last took, and the WhatsApp reminder for them."""
    last_medicines = _sale_medicines(sale)
    delta_days = (today - customer.next_refill_date).days
    return {
        "customer_id": customer.id,
        "name_en": customer.name_en,
        "name_ar": customer.name_ar or "",
        "phone": customer.phone or "",
        "chronic_conditions": (customer.chronic_conditions or "") if can_view_clinical else "",
        "next_refill_date": customer.next_refill_date.isoformat(),
        "days_overdue": max(0, delta_days),
        "days_until_due": max(0, -delta_days),
        "is_overdue": delta_days > 0,
        "last_sale_id": sale.id if sale else None,
        "last_sale_date": sale.created_at.isoformat() if (sale and sale.created_at) else None,
        "last_medicines": last_medicines,
        "whatsapp_url": whatsapp_url(customer.phone or "", _refill_reminder_message(customer, last_medicines, today)),
    }


def list_refills_due(db: Session, current_user: User, days: int, branch_id: Optional[int]) -> dict:
    eff_branch_id = _resolve_branch_filter(current_user, branch_id)
    today = clock.today()
    cutoff = today + timedelta(days=days)

    customers = _refill_customers(db, cutoff)
    latest_sales = _latest_sale_by_customer(db, [c.id for c in customers], eff_branch_id)
    can_view_clinical = has_role(current_user, "admin", "pharmacist")
    items = [_refill_row(c, latest_sales.get(c.id), today, can_view_clinical) for c in customers]
    return {"items": items, "total": len(items), "days": days}
