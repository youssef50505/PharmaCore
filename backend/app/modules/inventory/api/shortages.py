"""Shortage Radar (سجل النواقص) and Chronic Patient Refill Radar + WhatsApp bridge."""
from __future__ import annotations

import re
import urllib.parse
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.attribution import current_session_id
from app.core.database import get_db
from app.models import Branch, Customer, Medicine, Sale, ShortageRequest, User
from app.core.permissions import has_role, is_owner
from app.shared.search import escape_like, normalize_digits, normalize_query
from app.core.security import in_own_branch, log_audit, require_roles

router = APIRouter()

SHORTAGE_ROLES = ("admin", "pharmacist", "assistant")
VALID_STATUSES = {"open", "ordered", "fulfilled", "cancelled"}


class ShortageCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    item_name: str = Field(default="", max_length=160)
    medicine_id: Optional[int] = None
    branch_id: Optional[int] = None
    customer_name: str = Field(default="", max_length=140)
    customer_phone: str = Field(default="", max_length=40)
    requested_qty: int = Field(default=1, ge=1, le=100_000)
    notes: str = Field(default="", max_length=255)


class ShortageUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    status: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=255)
    requested_qty: Optional[int] = Field(default=None, ge=1, le=100_000)
    customer_name: Optional[str] = Field(default=None, max_length=140)
    customer_phone: Optional[str] = Field(default=None, max_length=40)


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
        raise HTTPException(status_code=403, detail="Your account is not linked to a branch.")
    if branch_id is not None and branch_id != current_user.branch_id:
        raise HTTPException(status_code=403, detail="You can only work in your own branch.")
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


@router.get("/api/shortages")
def list_shortages(
    status: Optional[str] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    search: str = Query(default=""),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    eff_branch_id = _resolve_branch_filter(current_user, branch_id)

    q = db.query(ShortageRequest)
    if eff_branch_id is not None:
        q = q.filter(ShortageRequest.branch_id == eff_branch_id)
    if status:
        clean_status = status.strip().lower()
        if clean_status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid shortage status filter.")
        q = q.filter(ShortageRequest.status == clean_status)

    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        q = q.filter(
            or_(
                ShortageRequest.item_name.ilike(like, escape="\\"),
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


@router.post("/api/shortages")
def create_shortage(
    payload: ShortageCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    eff_branch_id = payload.branch_id if payload.branch_id is not None else current_user.branch_id
    if not eff_branch_id:
        raise HTTPException(status_code=400, detail="Choose a branch.")
    if not in_own_branch(current_user, eff_branch_id):
        raise HTTPException(status_code=403, detail="You can only work in your own branch.")
    branch = db.query(Branch).filter(Branch.id == eff_branch_id).first()
    if not branch:
        raise HTTPException(status_code=404, detail="Branch not found.")

    item_name = (payload.item_name or "").strip()
    if payload.medicine_id is not None:
        med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
        if not med:
            raise HTTPException(status_code=404, detail="Medicine not found.")
        if not item_name:
            item_name = (med.name_ar or med.name_en or "").strip()

    if not item_name:
        raise HTTPException(status_code=400, detail="Item name is required.")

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


@router.patch("/api/shortages/{shortage_id}")
def update_shortage(
    shortage_id: int,
    payload: ShortageUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    row = db.query(ShortageRequest).filter(ShortageRequest.id == shortage_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Shortage request not found.")
    if not in_own_branch(current_user, row.branch_id):
        raise HTTPException(status_code=403, detail="You can only work in your own branch.")

    if payload.status is not None:
        next_status = payload.status.strip().lower()
        if next_status not in VALID_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid shortage status.")
        row.status = next_status
        if next_status == "fulfilled":
            row.fulfilled_at = clock.now()
        elif next_status in ("open", "ordered"):
            row.fulfilled_at = None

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


def _refill_reminder_message(cust: Customer, medicines: list[dict]) -> str:
    name = (cust.name_ar or cust.name_en or "").strip()
    due_str = cust.next_refill_date.isoformat() if cust.next_refill_date else ""
    med_names = [m["medicine_name_ar"] or m["medicine_name_en"] for m in medicines[:3] if (m.get("medicine_name_ar") or m.get("medicine_name_en"))]
    meds_part = f" ({'، '.join(med_names)})" if med_names else ""
    return (
        f"السلام عليكم أ/ {name}، نود تذكيركم بموعد إعادة صرف علاجكم الدوري{meds_part} "
        f"بتاريخ {due_str}. يسعدنا تجهيز الطلب لكم في الصيدلية."
    )


@router.get("/api/shortages/refills-due")
def list_refills_due(
    days: int = Query(default=7, ge=0, le=90),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(SHORTAGE_ROLES)),
):
    eff_branch_id = _resolve_branch_filter(current_user, branch_id)
    today = clock.today()
    cutoff = today + timedelta(days=days)

    customers = (
        db.query(Customer)
        .filter(
            Customer.is_active == True,  # noqa: E712
            Customer.next_refill_date.isnot(None),
            Customer.next_refill_date <= cutoff,
        )
        .order_by(Customer.next_refill_date.asc(), Customer.id.asc())
        .all()
    )

    cust_ids = [c.id for c in customers]
    latest_sales: dict[int, Sale] = {}
    for i in range(0, len(cust_ids), 500):
        sq = (
            db.query(Sale)
            .options(joinedload(Sale.items))
            .filter(
                Sale.customer_id.in_(cust_ids[i : i + 500]),
                Sale.status == "completed",
            )
        )
        if eff_branch_id is not None:
            sq = sq.filter(Sale.branch_id == eff_branch_id)
        for s in sq.order_by(Sale.created_at.desc(), Sale.id.desc()).all():
            if s.customer_id and s.customer_id not in latest_sales:
                latest_sales[s.customer_id] = s

    can_view_clinical = has_role(current_user, "admin", "pharmacist")
    items = []
    for c in customers:
        sale = latest_sales.get(c.id)
        last_medicines = (
            [
                {
                    "medicine_id": it.medicine_id,
                    "medicine_name_en": it.medicine_name_en,
                    "medicine_name_ar": it.medicine_name_ar,
                    "quantity": it.quantity,
                    "unit": it.unit or "box",
                }
                for it in sale.items
            ]
            if sale
            else []
        )
        delta_days = (today - c.next_refill_date).days
        items.append(
            {
                "customer_id": c.id,
                "name_en": c.name_en,
                "name_ar": c.name_ar or "",
                "phone": c.phone or "",
                "chronic_conditions": (c.chronic_conditions or "") if can_view_clinical else "",
                "next_refill_date": c.next_refill_date.isoformat(),
                "days_overdue": max(0, delta_days),
                "days_until_due": max(0, -delta_days),
                "is_overdue": delta_days > 0,
                "last_sale_id": sale.id if sale else None,
                "last_sale_date": sale.created_at.isoformat() if (sale and sale.created_at) else None,
                "last_medicines": last_medicines,
                "whatsapp_url": whatsapp_url(c.phone or "", _refill_reminder_message(c, last_medicines)),
            }
        )

    return {"items": items, "total": len(items), "days": days}
