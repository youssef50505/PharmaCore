from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel as _BM
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.database import WRITE_LOCK, get_db
from app.models import Customer, Driver, Sale, User
from app.core.permissions import has_role
from app.schemas import CustomerCreate, CustomerUpdate
from app.shared.search import escape_like, normalize_query
from app.core.security import get_current_user, log_audit
from app.shared.services import D, money_float
from app.modules.purchasing.api.suppliers_api import _row_with_etag

router = APIRouter()

# debt_balance is left out of the customer tag: sales and payments move it all day and would raise false conflicts.
_CUSTOMER_EDITABLE = ("name_en", "name_ar", "phone", "email", "address", "allergies", "chronic_conditions", "notes", "next_refill_date")


def customer_etag(c) -> str:
    return make_etag(c, _CUSTOMER_EDITABLE)


@router.get("/api/customers")
def list_customers(
    search: str = Query(default=""),
    limit: Optional[int] = Query(default=None, ge=1, le=1000),  # no limit = the whole list, which the POS picker filters client side
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(Customer).filter(Customer.is_active == True)
    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        import re as _re
        conds = [c.ilike(like, escape="\\") for c in (Customer.name_en, Customer.name_ar, Customer.phone, Customer.address)]
        # Customer code = sequential number (the id: 1, 2, 3...): searching "7" finds customer #7 exactly
        m_code = _re.match(r"^\s*#?0*(\d+)\s*$", term, _re.I)
        if m_code:
            conds.append(Customer.id == int(m_code.group(1)))
        q = q.filter(or_(*conds))
    # id as the tie-breaker keeps pages stable when two customers share a name
    customers = q.order_by(Customer.name_en.asc(), Customer.id.asc()).offset(offset)
    customers = (customers.limit(limit) if limit else customers).all()
    can_view_clinical = has_role(current_user, "admin", "pharmacist")

    # one grouped query for the whole page instead of a count+sum per customer
    ids = [c.id for c in customers]
    totals = {}
    for i in range(0, len(ids), 500):  # chunks keep the IN list under SQLite's bind-variable limit
        for cid, n, t in (
            db.query(Sale.customer_id, func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0))
            .filter(Sale.customer_id.in_(ids[i:i + 500]), Sale.status == "completed")
            .group_by(Sale.customer_id)
            .all()
        ):
            totals[cid] = (n, t)

    out = []
    for c in customers:
        stats = totals.get(c.id, (0, 0))
        out.append(
            {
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
                "next_refill_date": c.next_refill_date.isoformat() if c.next_refill_date else None,
                "total_orders": int(stats[0] or 0),
                "total_spent": money_float(D(stats[1] or 0)),
            }
        )
    return out


@router.post("/api/customers")
def create_customer(
    payload: CustomerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if db.query(Customer).filter(Customer.phone == payload.phone.strip()).first():
        raise HTTPException(status_code=400, detail="A customer with this phone number already exists.")
    cust = Customer(**payload.model_dump())
    db.add(cust)
    db.flush()
    log_audit(db, "CUSTOMER_CREATED", "customer", str(cust.id), f"Created customer {cust.name_en}", user=current_user)
    db.commit()
    db.refresh(cust)
    return cust


@router.put("/api/customers/{customer_id}")
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:
        return _update_customer_locked(customer_id, payload, db, current_user, if_match)


def _update_customer_locked(customer_id, payload, db, current_user, if_match):
    cust = db.query(Customer).filter(Customer.id == customer_id).with_for_update().first()
    if not cust:
        raise HTTPException(status_code=404, detail="Customer not found.")
    if not if_match_ok(if_match, customer_etag(cust)):
        raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)
    data = payload.model_dump(exclude_unset=True)
    if not has_role(current_user, "admin", "pharmacist"):
        if "debt_balance" in data:
            raise HTTPException(status_code=403, detail="Only administrators or pharmacists can modify customer debt balances.")
        data.pop("allergies", None)
        data.pop("chronic_conditions", None)
        data.pop("notes", None)
    for k, v in data.items():
        setattr(cust, k, v)
    log_audit(db, "CUSTOMER_UPDATED", "customer", str(cust.id), f"Updated fields: {', '.join(data.keys())}", user=current_user)
    db.commit()
    db.refresh(cust)
    return _row_with_etag(cust, customer_etag(cust))


@router.get("/api/customers/{customer_id}/purchases")
def customer_purchases(
    customer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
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
                {"name_en": i.medicine_name_en, "name_ar": i.medicine_name_ar, "quantity": i.quantity, "line_total": i.line_total}
                for i in s.items
            ],
        }
        for s in sales
    ]


class _DriverIn(_BM):
    name: Optional[str] = None
    phone: Optional[str] = None
    is_active: Optional[bool] = None


def _driver_out(d: Driver) -> dict:
    return {"id": d.id, "name": d.name, "phone": d.phone or "", "is_active": bool(d.is_active)}


@router.get("/api/drivers")
def list_drivers(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return [_driver_out(d) for d in db.query(Driver).order_by(Driver.is_active.desc(), Driver.name.asc()).all()]


@router.post("/api/drivers")
def create_driver(payload: _DriverIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not has_role(current_user, "admin", "pharmacist"):
        raise HTTPException(status_code=403, detail="Only administrators or pharmacists can manage drivers.")
    name = (payload.name or "").strip()
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="اسم السائق مطلوب.")
    d = Driver(name=name[:140], phone=(payload.phone or "").strip()[:40], is_active=True)
    db.add(d)
    db.commit()
    db.refresh(d)
    log_audit(db, "DRIVER_CREATED", "driver", str(d.id), f"{d.name} {d.phone}", user=current_user)
    db.commit()
    return _driver_out(d)


@router.put("/api/drivers/{driver_id}")
def update_driver(driver_id: int, payload: _DriverIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if not has_role(current_user, "admin", "pharmacist"):
        raise HTTPException(status_code=403, detail="Only administrators or pharmacists can manage drivers.")
    d = db.query(Driver).filter(Driver.id == driver_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="Driver not found.")
    if payload.name is not None and len(payload.name.strip()) >= 2:
        d.name = payload.name.strip()[:140]
    if payload.phone is not None:
        d.phone = payload.phone.strip()[:40]
    if payload.is_active is not None:
        d.is_active = payload.is_active
    db.commit()
    db.refresh(d)
    log_audit(db, "DRIVER_UPDATED", "driver", str(d.id), f"{d.name} {d.phone} active={d.is_active}", user=current_user)
    db.commit()
    return _driver_out(d)
