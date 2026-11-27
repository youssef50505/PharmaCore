from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import List, Optional
from ..search import escape_like, normalize_query
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func, or_, update
from sqlalchemy.orm import Session, joinedload

from ..concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from ..database import WRITE_LOCK, get_db
from ..models import (
    Branch,
    Customer,
    Driver,
    Expense,
    Medicine,
    MedicineBatch,
    Notification,
    PurchaseOrder,
    PurchaseOrderItem,
    Sale,
    StockMovement,
    Supplier,
    SupplierCreditNote,
    SupplierPayment,
    User,
)
from ..permissions import can_purchase, can_see_profit, has_role, permissions_for
from ..schemas import (
    CustomerCreate,
    CustomerUpdate,
    PurchaseOrderCreate,
    ReceivePORequest,
    StockAdjustmentIn,
    StocktakeItemIn,
    SupplierCreate,
    SupplierPaymentIn,
    SupplierReturnIn,
    SupplierUpdate,
)
from ..security import get_current_user, in_own_branch, log_audit, require_roles
from ..services import D, get_settings_dict, money_float, money_round, next_sequence_number, payment_terms_days
from .. import clock

router = APIRouter()


def require_page(page: str):
    """Read guard: the caller's role (plus the owner's per-employee overrides) must own this menu page.
    Stock cost, expiry value and supplier money sit behind these pages; delivery and assistants have none of them."""

    def checker(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)) -> User:
        if page not in permissions_for(current_user, get_settings_dict(db))["pages"]:
            raise HTTPException(status_code=403, detail=f"Permission denied. No access to the {page} page.")
        return current_user

    return checker


def _require_own_branch(user: User, branch_id) -> None:
    """Objects found by id carry their own branch; the router-level branch guard cannot see it."""
    if not in_own_branch(user, branch_id):
        raise HTTPException(status_code=403, detail="Permission denied. This belongs to another branch.")


# =========================
# 5. INVENTORY MANAGEMENT
# =========================
def _batch_sell_price(b: MedicineBatch):
    """The batch's own selling price, falling back to the medicine's default."""
    return b.selling_price if b.selling_price is not None else (b.medicine.selling_price if b.medicine else 0)


def _stock_valuation(active_batches: list, user: User) -> dict:
    """Units and retail value for everyone; cost value and profit only for who may see profit (as on the dashboard)."""
    cost_value = money_float(sum((D(b.quantity) * D(b.purchase_price) for b in active_batches), Decimal("0")))
    retail_value = money_float(sum((D(b.quantity) * D(_batch_sell_price(b)) for b in active_batches), Decimal("0")))
    valuation = {
        "total_active_units": sum(b.quantity for b in active_batches),
        "total_batches": len(active_batches),
        "retail_value": retail_value,
    }
    if can_see_profit(user):
        valuation["cost_value"] = cost_value
        valuation["potential_profit"] = money_float(D(retail_value) - D(cost_value))
    return valuation


def _reorder_suggestions(db: Session, branch_id: Optional[int], today: date) -> list:
    """Active medicines at or under their minimum stock, with a suggested order size and its estimated cost."""
    suggestions = []
    for m in db.query(Medicine).options(joinedload(Medicine.batches)).filter(Medicine.is_active == True).all():
        sellable = [b for b in m.batches if (not branch_id or b.branch_id == branch_id) and b.status == "active" and b.expiry_date > today]
        available = sum(b.quantity for b in sellable)
        if available > m.min_stock:
            continue
        suggested_qty = max(m.min_stock * 2 - available, 10)
        suggestions.append(
            {
                "medicine_id": m.id,
                "name_en": m.name_en,
                "name_ar": m.name_ar,
                "barcode": m.barcode,
                "available_quantity": available,
                "min_stock": m.min_stock,
                "suggested_order_qty": suggested_qty,
                "estimated_cost": money_float(D(suggested_qty) * D(m.purchase_price)),
            }
        )
    return suggestions


def _overview_batch_row(b: MedicineBatch, today: date) -> dict:
    return {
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
        "initial_quantity": b.initial_quantity,
        "purchase_price": b.purchase_price,
        "selling_price": _batch_sell_price(b),
        "status": "expired" if (b.expiry_date <= today and b.status == "active") else b.status,
    }


def _movement_row(mv: StockMovement) -> dict:
    return {
        "id": mv.id,
        "medicine_name_en": mv.medicine.name_en if mv.medicine else "",
        "medicine_name_ar": mv.medicine.name_ar if mv.medicine else "",
        "batch_number": mv.batch.batch_number if mv.batch else "",
        "branch_name_en": mv.branch.name_en if mv.branch else "",
        "movement_type": mv.movement_type,
        "quantity_change": mv.quantity_change,
        "unit_cost": mv.unit_cost,
        "reason": mv.reason,
        "user_name": mv.user.full_name_en if mv.user else "System",
        "created_at": mv.created_at.isoformat(),
    }


def _recent_movements(db: Session, branch_id: Optional[int], limit: int = 50) -> list:
    q = (
        db.query(StockMovement)
        .options(joinedload(StockMovement.medicine), joinedload(StockMovement.branch), joinedload(StockMovement.user), joinedload(StockMovement.batch))
        .order_by(StockMovement.created_at.desc())
    )
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    return q.limit(limit).all()


@router.get("/api/inventory/overview")
def inventory_overview(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("inventory")),
):
    today = clock.today()
    q = (
        db.query(MedicineBatch)
        .options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch), joinedload(MedicineBatch.supplier))
        .order_by(MedicineBatch.expiry_date.asc())
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    batches = q.all()
    active_batches = [b for b in batches if b.status == "active" and b.quantity > 0 and b.expiry_date > today]

    return {
        "valuation": _stock_valuation(active_batches, current_user),
        "reorder_suggestions": _reorder_suggestions(db, branch_id, today),
        "batches": [_overview_batch_row(b, today) for b in batches],
        "movements": [_movement_row(mv) for mv in _recent_movements(db, branch_id)],
    }


@router.post("/api/inventory/adjust")
def adjust_inventory(
    payload: StockAdjustmentIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    today = clock.today()
    with WRITE_LOCK:
        if payload.batch_id:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == payload.batch_id).first()
        else:
            batch = (
                db.query(MedicineBatch)
                .filter(MedicineBatch.medicine_id == payload.medicine_id, MedicineBatch.branch_id == payload.branch_id)
                .order_by(MedicineBatch.expiry_date.asc())
                .first()
            )
        if not batch:
            raise HTTPException(status_code=404, detail="Matching batch not found in this branch.")
        _require_own_branch(current_user, batch.branch_id)
        if batch.medicine_id != payload.medicine_id or batch.branch_id != payload.branch_id:
            raise HTTPException(status_code=400, detail="This batch does not belong to that medicine and branch.")

        if payload.movement_type == "adjustment_in":
            if batch.status in ("expired", "disposed", "returned") or batch.expiry_date <= today:
                raise HTTPException(status_code=400, detail="Cannot add stock onto an expired, disposed, or returned batch.")
            delta = payload.quantity
            db.execute(
                update(MedicineBatch)
                .where(MedicineBatch.id == batch.id)
                .values(quantity=MedicineBatch.quantity + delta)
            )
        elif payload.movement_type in ("adjustment_out", "damage", "return_supplier"):
            res = db.execute(
                update(MedicineBatch)
                .where(MedicineBatch.id == batch.id, MedicineBatch.quantity >= payload.quantity)
                .values(quantity=MedicineBatch.quantity - payload.quantity)
            )
            if res.rowcount != 1:
                raise HTTPException(status_code=400, detail=f"Cannot deduct {payload.quantity}; batch only has {batch.quantity}.")
            delta = -payload.quantity
        else:
            raise HTTPException(status_code=400, detail="Unsupported movement_type.")

        db.add(
            StockMovement(
                medicine_id=batch.medicine_id,
                batch_id=batch.id,
                branch_id=batch.branch_id,
                movement_type=payload.movement_type,
                quantity_change=delta,
                unit_cost=batch.purchase_price,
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
                    amount=money_float(D(payload.quantity) * D(batch.purchase_price)),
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
        db.commit()
        db.refresh(batch)
        return {"status": "ok", "batch_id": batch.id, "new_quantity": batch.quantity}


@router.post("/api/inventory/stocktake")
def apply_stocktake(
    items: List[StocktakeItemIn],
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager", "pharmacist"])),
):
    results = []
    with WRITE_LOCK:
        found = {b.id: b for b in db.query(MedicineBatch).filter(MedicineBatch.id.in_({i.batch_id for i in items})).all()}
        for item in items:  # check everything first so a bad row does not leave a half-applied count
            if item.batch_id not in found:
                raise HTTPException(status_code=404, detail=f"Batch #{item.batch_id} not found.")
            if not in_own_branch(current_user, found[item.batch_id].branch_id):
                raise HTTPException(status_code=403, detail="You can only count stock in your own branch.")
        for item in items:
            batch = found[item.batch_id]
            diff = item.physical_quantity - batch.quantity
            if diff == 0:
                continue
            batch.quantity = item.physical_quantity
            db.add(
                StockMovement(
                    medicine_id=batch.medicine_id,
                    batch_id=batch.id,
                    branch_id=batch.branch_id,
                    movement_type="stocktake",
                    quantity_change=diff,
                    unit_cost=batch.purchase_price,
                    reason=item.reason,
                    user_id=current_user.id,
                )
            )
            results.append({"batch_id": batch.id, "variance": diff, "new_quantity": batch.quantity})
        log_audit(db, "STOCKTAKE_APPLIED", "inventory", details=f"Adjusted {len(results)} batches during stocktake.", user=current_user)
        db.commit()
    return {"adjusted_count": len(results), "results": results}


# =========================
# 6. EXPIRATION MANAGEMENT (FEFO)
# =========================
@router.get("/api/expirations")
def list_expirations(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("expirations")),
):
    today = clock.today()
    q = (
        db.query(MedicineBatch)
        .options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch), joinedload(MedicineBatch.supplier))
        .filter(MedicineBatch.quantity > 0)
        .order_by(MedicineBatch.expiry_date.asc())
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    batches = q.all()

    buckets = {"expired": [], "critical_30": [], "warning_90": [], "safe": [], "disposed_or_returned": []}
    for b in batches:
        days_left = (b.expiry_date - today).days
        rec = {
            "id": b.id,
            "medicine_id": b.medicine_id,
            "medicine_name_en": b.medicine.name_en if b.medicine else "",
            "medicine_name_ar": b.medicine.name_ar if b.medicine else "",
            "barcode": b.medicine.barcode if b.medicine else "",
            "branch_name_en": b.branch.name_en if b.branch else "",
            "branch_name_ar": b.branch.name_ar if b.branch else "",
            "supplier_name": b.supplier.name_en if b.supplier else "",
            "batch_number": b.batch_number,
            "expiry_date": b.expiry_date.isoformat(),
            "days_left": days_left,
            "quantity": b.quantity,
            "cost_value": money_float(D(b.quantity) * D(b.purchase_price)),
            "status": "expired" if (days_left <= 0 and b.status == "active") else b.status,
        }
        if b.status in ("disposed", "returned"):
            buckets["disposed_or_returned"].append(rec)
        elif days_left <= 0 or b.status == "expired":
            buckets["expired"].append(rec)
        elif days_left <= 30:
            buckets["critical_30"].append(rec)
        elif days_left <= 90:
            buckets["warning_90"].append(rec)
        else:
            buckets["safe"].append(rec)

    return {
        "counts": {
            "expired": len(buckets["expired"]),
            "critical_30": len(buckets["critical_30"]),
            "warning_90": len(buckets["warning_90"]),
            "safe": len(buckets["safe"]),
            "expired_value": money_float(sum((D(x["cost_value"]) for x in buckets["expired"]), Decimal("0"))),
            "near_expiry_value": money_float(
                sum((D(x["cost_value"]) for x in buckets["critical_30"] + buckets["warning_90"]), Decimal("0"))
            ),
        },
        "buckets": buckets,
    }


@router.post("/api/expirations/{batch_id}/action")
def handle_expired_batch(
    batch_id: int,
    action: str = Query(pattern="^(dispose|return_supplier)$"),
    reason: str = Query(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    with WRITE_LOCK:
        batch = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first()
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found.")
        if not in_own_branch(current_user, batch.branch_id):
            raise HTTPException(status_code=404, detail="Batch not found.")  # another branch's stock is not visible to staff
        qty = batch.quantity
        if qty <= 0:
            raise HTTPException(status_code=400, detail="Batch already has zero stock.")

        batch.quantity = 0
        batch.status = "disposed" if action == "dispose" else "returned"
        loss_val = money_round(D(qty) * D(batch.purchase_price))

        db.add(
            StockMovement(
                medicine_id=batch.medicine_id,
                batch_id=batch.id,
                branch_id=batch.branch_id,
                movement_type="disposal" if action == "dispose" else "return_supplier",
                quantity_change=-qty,
                unit_cost=batch.purchase_price,
                reason=reason or f"Expired batch {action}",
                user_id=current_user.id,
            )
        )
        if action == "dispose":
            db.add(
                Expense(
                    branch_id=batch.branch_id,
                    category="damage_loss",
                    description=f"Expired batch disposal ({batch.batch_number}, {qty} units)",
                    amount=money_float(loss_val),
                    payment_method="internal",
                    expense_date=clock.today(),
                    recorded_by=current_user.id,
                )
            )
        elif action == "return_supplier" and batch.supplier_id:
            sup = db.query(Supplier).filter(Supplier.id == batch.supplier_id).first()
            if sup:
                sup.balance_due = money_float(max(Decimal("0"), D(sup.balance_due) - loss_val))

        log_audit(db, f"BATCH_{action.upper()}", "batch", str(batch.id), f"{action} {qty} units of {batch.batch_number}", user=current_user)
        db.commit()
        return {"status": batch.status, "cleared_quantity": qty}


# =========================
# 7. SUPPLIERS & PURCHASING
# =========================
def require_purchase_access(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    """Create and receive purchase orders: purchasing staff, plus assistants when the owner enables it in settings."""
    if not can_purchase(current_user, get_settings_dict(db)):
        raise HTTPException(status_code=403, detail="Permission denied. You do not have purchasing access.")
    return current_user


_SUPPLIER_EDITABLE = ("name_en", "name_ar", "contact_person", "phone", "email", "address", "tax_id", "payment_terms")
# debt_balance is left out of the customer tag: sales and payments move it all day and would raise false conflicts.
_CUSTOMER_EDITABLE = ("name_en", "name_ar", "phone", "email", "address", "allergies", "chronic_conditions", "notes", "next_refill_date")


def supplier_etag(s) -> str:
    return make_etag(s, _SUPPLIER_EDITABLE)


def customer_etag(c) -> str:
    return make_etag(c, _CUSTOMER_EDITABLE)


def _row_with_etag(obj, etag: str) -> dict:
    row = {col.name: getattr(obj, col.name) for col in obj.__table__.columns}
    row["etag"] = etag
    return row


@router.get("/api/suppliers")
def list_suppliers(
    include_inactive: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    q = db.query(Supplier)
    if not (include_inactive and has_role(current_user, "admin", "inventory_manager")):
        q = q.filter(Supplier.is_active == True)
    suppliers = q.order_by(Supplier.name_en.asc()).all()
    out = []
    for s in suppliers:
        po_count = db.query(func.count(PurchaseOrder.id)).filter(PurchaseOrder.supplier_id == s.id).scalar() or 0
        total_purchased = (
            db.query(func.coalesce(func.sum(PurchaseOrder.total_amount), 0.0))
            .filter(PurchaseOrder.supplier_id == s.id, PurchaseOrder.status != "cancelled")
            .scalar()
        )
        out.append(
            {
                "id": s.id,
                "etag": supplier_etag(s),
                "name_en": s.name_en,
                "name_ar": s.name_ar,
                "contact_person": s.contact_person,
                "phone": s.phone,
                "email": s.email,
                "address": s.address,
                "tax_id": s.tax_id,
                "payment_terms": s.payment_terms,
                "is_active": s.is_active,
                "balance_due": money_float(D(s.balance_due)),
                "po_count": po_count,
                "total_purchased": money_float(D(total_purchased)),
            }
        )
    return out


@router.post("/api/suppliers")
def create_supplier(
    payload: SupplierCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
):
    sup = Supplier(**payload.model_dump())
    db.add(sup)
    db.flush()
    log_audit(db, "SUPPLIER_CREATED", "supplier", str(sup.id), f"Added supplier {sup.name_en}", user=current_user)
    db.commit()
    db.refresh(sup)
    return sup


@router.put("/api/suppliers/{supplier_id}")
def update_supplier(
    supplier_id: int,
    payload: SupplierUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:
        sup = db.query(Supplier).filter(Supplier.id == supplier_id).with_for_update().first()
        if not sup:
            raise HTTPException(status_code=404, detail="Supplier not found.")
        if not if_match_ok(if_match, supplier_etag(sup)):
            raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)
        changes = payload.model_dump(exclude_unset=True)
        for k, v in changes.items():
            setattr(sup, k, v)
        if changes:
            log_audit(db, "SUPPLIER_UPDATED", "supplier", str(sup.id), f"Updated {', '.join(sorted(changes))}", user=current_user)
        db.commit()
        db.refresh(sup)
        return _row_with_etag(sup, supplier_etag(sup))


@router.post("/api/suppliers/{supplier_id}/deactivate")
def deactivate_supplier(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
):
    with WRITE_LOCK:
        sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
        if not sup:
            raise HTTPException(status_code=404, detail="Supplier not found.")
        if not sup.is_active:
            raise HTTPException(status_code=400, detail="Supplier is already deactivated.")
        if D(sup.balance_due) > Decimal("0"):
            raise HTTPException(
                status_code=400,
                detail=f"Settle the outstanding balance ({sup.balance_due:.2f} EGP) before deactivating this supplier.",
            )
        sup.is_active = False
        log_audit(db, "SUPPLIER_DEACTIVATED", "supplier", str(sup.id), f"Deactivated {sup.name_en}", user=current_user, severity="warning")
        db.commit()
        return {"status": "deactivated"}


@router.post("/api/suppliers/{supplier_id}/reactivate")
def reactivate_supplier(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="Supplier not found.")
    if sup.is_active:
        raise HTTPException(status_code=400, detail="Supplier is already active.")
    sup.is_active = True
    log_audit(db, "SUPPLIER_REACTIVATED", "supplier", str(sup.id), f"Reactivated {sup.name_en}", user=current_user)
    db.commit()
    return {"status": "active"}


@router.get("/api/suppliers/{supplier_id}/payments")
def list_supplier_payments(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="Supplier not found.")
    pays = (
        db.query(SupplierPayment)
        .filter(SupplierPayment.supplier_id == supplier_id)
        .order_by(SupplierPayment.paid_at.desc())
        .all()
    )
    out = []
    for p in pays:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == p.purchase_order_id).first() if p.purchase_order_id else None
        payer = db.query(User).filter(User.id == p.paid_by).first() if p.paid_by else None
        out.append(
            {
                "id": p.id,
                "amount": money_float(D(p.amount)),
                "payment_method": p.payment_method,
                "reference_no": p.reference_no,
                "notes": p.notes,
                "paid_at": p.paid_at.isoformat() if p.paid_at else None,
                "paid_by_name": payer.full_name_en if payer else "",
                "purchase_order_id": p.purchase_order_id,
                "po_number": po.po_number if po else None,
            }
        )
    return out


@router.post("/api/suppliers/{supplier_id}/returns")
def return_to_supplier(
    supplier_id: int,
    payload: SupplierReturnIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    """Return stock (recall, overstock, damaged) to the supplier that delivered it and issue a credit note."""
    with WRITE_LOCK:
        sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
        if not sup:
            raise HTTPException(status_code=404, detail="Supplier not found.")
        batch = db.query(MedicineBatch).filter(MedicineBatch.id == payload.batch_id).first()
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found.")
        if batch.supplier_id != sup.id:
            raise HTTPException(status_code=400, detail="This batch was not supplied by this supplier.")
        if batch.status != "active":
            raise HTTPException(status_code=400, detail=f"Batch is {batch.status}; only active batches can be returned.")
        if payload.quantity > batch.quantity:
            raise HTTPException(status_code=400, detail=f"Only {batch.quantity} units are in stock for this batch.")
        amount = money_round(D(payload.quantity) * D(batch.purchase_price))
        bal = D(sup.balance_due)
        applied = min(amount, bal) if bal > Decimal("0") else Decimal("0")
        batch.quantity -= payload.quantity
        if batch.quantity == 0:
            batch.status = "returned"
        seq_val = next_sequence_number(db, "credit_note", start_at=0)
        cn = SupplierCreditNote(
            credit_number=f"CN-{clock.today().year}-{seq_val:04d}",
            supplier_id=sup.id,
            batch_id=batch.id,
            purchase_order_id=batch.purchase_order_id,
            medicine_id=batch.medicine_id,
            quantity=payload.quantity,
            amount=money_float(amount),
            applied_amount=money_float(applied),
            reason=payload.reason.strip(),
            created_by=current_user.id,
        )
        db.add(cn)
        db.add(
            StockMovement(
                medicine_id=batch.medicine_id,
                batch_id=batch.id,
                branch_id=batch.branch_id,
                movement_type="return_supplier",
                quantity_change=-payload.quantity,
                unit_cost=batch.purchase_price,
                reference_type="SUPPLIER_RETURN",
                reference_id=sup.id,
                reason=f"Returned to {sup.name_en}: {payload.reason.strip()}",
                user_id=current_user.id,
            )
        )
        sup.balance_due = money_float(bal - applied)
        log_audit(db, "SUPPLIER_RETURN", "supplier", str(sup.id),
                  f"{cn.credit_number}: {payload.quantity} units of batch {batch.batch_number}, credit {float(amount):.2f} EGP",
                  user=current_user, severity="warning")
        db.commit()
        return {
            "credit_number": cn.credit_number,
            "amount": money_float(amount),
            "applied_to_balance": money_float(applied),
            "unapplied_credit": money_float(amount - applied),
            "new_balance_due": sup.balance_due,
        }


@router.get("/api/suppliers/{supplier_id}/returnable-batches")
def returnable_batches(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
):
    if not db.query(Supplier.id).filter(Supplier.id == supplier_id).first():
        raise HTTPException(status_code=404, detail="Supplier not found.")
    batches = (
        db.query(MedicineBatch)
        .options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch))
        .filter(MedicineBatch.supplier_id == supplier_id, MedicineBatch.status == "active", MedicineBatch.quantity > 0)
        .order_by(MedicineBatch.expiry_date.asc())
        .all()
    )
    return [
        {
            "batch_id": b.id,
            "batch_number": b.batch_number,
            "medicine_name_en": b.medicine.name_en if b.medicine else "",
            "medicine_name_ar": b.medicine.name_ar if b.medicine else "",
            "branch_name_en": b.branch.name_en if b.branch else "",
            "quantity": b.quantity,
            "expiry_date": b.expiry_date.isoformat(),
            "unit_cost": money_float(D(b.purchase_price)),
        }
        for b in batches
    ]


@router.get("/api/suppliers/{supplier_id}/credit-notes")
def list_credit_notes(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    if not db.query(Supplier.id).filter(Supplier.id == supplier_id).first():
        raise HTTPException(status_code=404, detail="Supplier not found.")
    notes = (db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == supplier_id)
             .order_by(SupplierCreditNote.created_at.desc(), SupplierCreditNote.id.desc()).all())
    out = []
    for n in notes:
        med = db.query(Medicine).filter(Medicine.id == n.medicine_id).first() if n.medicine_id else None
        out.append({
            "id": n.id, "credit_number": n.credit_number, "quantity": n.quantity,
            "amount": money_float(D(n.amount)), "applied_amount": money_float(D(n.applied_amount)),
            "unapplied_credit": money_float(D(n.amount) - D(n.applied_amount)),
            "reason": n.reason, "medicine_name_en": med.name_en if med else "",
            "medicine_name_ar": med.name_ar if med else "",
            "created_at": n.created_at.isoformat() if n.created_at else None,
        })
    return out


@router.get("/api/suppliers/{supplier_id}/statement")
def supplier_statement(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="Supplier not found.")
    pos = (
        db.query(PurchaseOrder)
        .filter(PurchaseOrder.supplier_id == supplier_id)
        .order_by(PurchaseOrder.created_at.desc())
        .all()
    )
    pays = (
        db.query(SupplierPayment)
        .filter(SupplierPayment.supplier_id == supplier_id)
        .order_by(SupplierPayment.paid_at.desc())
        .all()
    )
    total_purchased = sum((D(p.total_amount) for p in pos if p.status != "cancelled"), Decimal("0"))
    total_paid = sum((D(p.amount) for p in pays), Decimal("0"))
    return {
        "supplier_id": sup.id,
        "name_en": sup.name_en,
        "name_ar": sup.name_ar,
        "payment_terms": sup.payment_terms,
        "is_active": sup.is_active,
        "balance_due": money_float(D(sup.balance_due)),
        "total_purchased": money_float(total_purchased),
        "total_paid": money_float(total_paid),
        "purchase_orders": [
            {
                "id": p.id,
                "po_number": p.po_number,
                "status": p.status,
                "order_date": p.order_date.isoformat() if p.order_date else None,
                "total_amount": money_float(D(p.total_amount)),
                "paid_amount": money_float(D(p.paid_amount)),
            }
            for p in pos
        ],
        "payments": [
            {
                "id": p.id,
                "amount": money_float(D(p.amount)),
                "payment_method": p.payment_method,
                "reference_no": p.reference_no,
                "paid_at": p.paid_at.isoformat() if p.paid_at else None,
                "purchase_order_id": p.purchase_order_id,
            }
            for p in pays
        ],
    }


BUCKET_KEYS = ("current", "1-30", "31-60", "61-90", "90+")


def _po_received_value(po) -> Decimal:
    """What the pharmacy actually owes for a PO: received quantity x unit cost, never the ordered quantity."""
    return sum((money_round(D(i.quantity_received) * D(i.unit_cost)) for i in po.items), Decimal("0"))


def _payables_aging(db: Session) -> list:
    """Per-supplier payable buckets by due date (receipt date + payment terms).
    On-account payments are allocated to the oldest open POs first (FIFO)."""
    today = clock.today()
    out = []
    for sup in db.query(Supplier).filter(Supplier.is_active == True).all():
        bal = D(sup.balance_due)
        if bal <= Decimal("0"):
            continue
        days = payment_terms_days(sup.payment_terms)
        pos = (
            db.query(PurchaseOrder)
            .options(joinedload(PurchaseOrder.items))
            .filter(PurchaseOrder.supplier_id == sup.id, PurchaseOrder.status.in_(["received", "partial"]))
            .order_by(PurchaseOrder.order_date.asc())
            .all()
        )
        buckets = {k: Decimal("0") for k in BUCKET_KEYS}
        overdue_pos = []
        max_overdue = 0
        remaining = bal
        for p in pos:
            po_outstanding = max(_po_received_value(p) - D(p.paid_amount), Decimal("0"))
            if po_outstanding <= Decimal("0") or remaining <= Decimal("0"):
                continue
            owed = min(po_outstanding, remaining)
            remaining -= owed
            base = p.received_date or p.order_date or today
            due = base + timedelta(days=days)
            od = (today - due).days
            if od <= 0:
                buckets["current"] += owed
            elif od <= 30:
                buckets["1-30"] += owed
            elif od <= 60:
                buckets["31-60"] += owed
            elif od <= 90:
                buckets["61-90"] += owed
            else:
                buckets["90+"] += owed
            if od > 0:
                max_overdue = max(max_overdue, od)
                overdue_pos.append(
                    {"po_number": p.po_number, "due_date": due.isoformat(), "days_overdue": od, "outstanding": money_float(owed)}
                )
        # balance not allocatable to a received/partial PO (e.g. goods not received yet) is not overdue
        buckets["current"] += max(remaining, Decimal("0"))
        entry = {
            "supplier_id": sup.id,
            "name_en": sup.name_en,
            "name_ar": sup.name_ar,
            "payment_terms": sup.payment_terms,
            "balance_due": money_float(bal),
            "buckets": {k: money_float(v) for k, v in buckets.items()},
            "overdue_total": money_float(bal - buckets["current"]),
            "max_days_overdue": max_overdue,
            "overdue_pos": overdue_pos,
        }
        out.append(entry)
    out.sort(key=lambda e: e["balance_due"], reverse=True)
    return out


@router.get("/api/purchases/payables-aging")
def payables_aging(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    aging = _payables_aging(db)
    overdue_suppliers = [e for e in aging if e["overdue_total"] > 0]
    overdue_total = sum((D(e["overdue_total"]) for e in overdue_suppliers), Decimal("0"))
    if overdue_suppliers:
        # one shared overdue notification (same one the background scan keeps fresh), and only when the owner left the rule on
        from ..alerts import _payables, rule_enabled
        if rule_enabled(get_settings_dict(db), "payables"):
            _payables(db)
            db.commit()
    return {
        "as_of": clock.today().isoformat(),
        "overdue_total": money_float(overdue_total),
        "suppliers": aging,
    }


@router.get("/api/suppliers/{supplier_id}/price-history")
def supplier_price_history(
    supplier_id: int,
    medicine_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise HTTPException(status_code=404, detail="Supplier not found.")
    q = (
        db.query(PurchaseOrderItem, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrderItem.purchase_order_id == PurchaseOrder.id)
        .options(joinedload(PurchaseOrderItem.medicine))
        .filter(PurchaseOrder.supplier_id == supplier_id, PurchaseOrder.status != "cancelled")
    )
    if medicine_id:
        q = q.filter(PurchaseOrderItem.medicine_id == medicine_id)
    rows = q.order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc()).limit(300).all()
    return [
        {
            "medicine_id": it.medicine_id,
            "medicine_name_en": it.medicine.name_en if it.medicine else "",
            "medicine_name_ar": it.medicine.name_ar if it.medicine else "",
            "unit_cost": money_float(D(it.unit_cost)),
            "quantity_ordered": it.quantity_ordered,
            "po_number": po.po_number,
            "order_date": po.order_date.isoformat() if po.order_date else None,
        }
        for it, po in rows
    ]


@router.get("/api/purchases")
def list_purchase_orders(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    q = (
        db.query(PurchaseOrder)
        .options(
            joinedload(PurchaseOrder.supplier),
            joinedload(PurchaseOrder.branch),
            joinedload(PurchaseOrder.items).joinedload(PurchaseOrderItem.medicine),
        )
        .order_by(PurchaseOrder.created_at.desc())
    )
    if branch_id:
        q = q.filter(PurchaseOrder.branch_id == branch_id)
    orders = q.all()
    return [
        {
            "id": po.id,
            "po_number": po.po_number,
            "supplier_id": po.supplier_id,
            "supplier_name_en": po.supplier.name_en if po.supplier else "",
            "supplier_name_ar": po.supplier.name_ar if po.supplier else "",
            "branch_id": po.branch_id,
            "branch_name_en": po.branch.name_en if po.branch else "",
            "status": po.status,
            "total_amount": po.total_amount,
            "paid_amount": po.paid_amount,
            "order_date": po.order_date.isoformat() if po.order_date else None,
            "expected_date": po.expected_date.isoformat() if po.expected_date else None,
            "received_date": po.received_date.isoformat() if po.received_date else None,
            "notes": po.notes,
            "items": [
                {
                    "id": it.id,
                    "medicine_id": it.medicine_id,
                    "medicine_name_en": it.medicine.name_en if it.medicine else "",
                    "medicine_name_ar": it.medicine.name_ar if it.medicine else "",
                    "quantity_ordered": it.quantity_ordered,
                    "quantity_received": it.quantity_received,
                    "quantity_remaining": max(0, it.quantity_ordered - it.quantity_received),
                    "unit_cost": it.unit_cost,
                    "line_total": money_float(D(it.quantity_ordered) * D(it.unit_cost)),
                    "batch_number": it.batch_number,
                    "expiry_date": it.expiry_date.isoformat() if it.expiry_date else None,
                }
                for it in po.items
            ],
        }
        for po in orders
    ]


@router.post("/api/purchases")
def create_purchase_order(
    payload: PurchaseOrderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_purchase_access),
):
    if not payload.items:
        raise HTTPException(status_code=400, detail="Purchase order must contain at least one item.")
    with WRITE_LOCK:
        seq_val = next_sequence_number(db, "po", start_at=102)
        po_number = f"PO-{clock.today().year}-{seq_val:04d}"
        total = money_float(sum((D(i.quantity_ordered) * D(i.unit_cost) for i in payload.items), Decimal("0")))

        po = PurchaseOrder(
            po_number=po_number,
            supplier_id=payload.supplier_id,
            branch_id=payload.branch_id,
            status="pending",
            total_amount=total,
            paid_amount=0.0,
            order_date=clock.today(),
            expected_date=payload.expected_date or (clock.today() + timedelta(days=3)),
            notes=payload.notes,
            created_by=current_user.id,
            items=[
                PurchaseOrderItem(
                    medicine_id=i.medicine_id,
                    quantity_ordered=i.quantity_ordered,
                    unit_cost=money_float(D(i.unit_cost)),
                )
                for i in payload.items
            ],
        )
        db.add(po)
        db.flush()
        db.add(
            Notification(
                title_en=f"New Purchase Order {po_number}",
                title_ar=f"أمر شراء جديد {po_number}",
                message_en=f"Created purchase order worth {total:,.2f} EGP.",
                message_ar=f"تم إنشاء أمر شراء بقيمة {total:,.2f} ج.م.",
                category="purchase",
                severity="info",
                branch_id=payload.branch_id,
            )
        )
        log_audit(db, "PO_CREATED", "purchase_order", str(po.id), f"{po_number} total {total:.2f} EGP", user=current_user)
        db.commit()
        return {"id": po.id, "po_number": po.po_number, "total_amount": po.total_amount}


@router.post("/api/purchases/{po_id}/receive")
def receive_purchase_order(
    po_id: int,
    payload: ReceivePORequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_purchase_access),
):
    today = clock.today()
    if not payload.items:
        raise HTTPException(status_code=400, detail="Nothing to receive: add at least one item.")
    with WRITE_LOCK:
        po = db.query(PurchaseOrder).options(joinedload(PurchaseOrder.items)).filter(PurchaseOrder.id == po_id).with_for_update(of=PurchaseOrder).first()
        if not po:
            raise HTTPException(status_code=404, detail="Purchase order not found.")
        _require_own_branch(current_user, po.branch_id)
        if po.status in ("received", "cancelled"):
            raise HTTPException(status_code=400, detail=f"Cannot receive purchase order with status '{po.status}'.")

        items_map = {it.id: it for it in po.items}
        received_total_value = Decimal("0")
        price_changes = []

        for rec in payload.items:
            it = items_map.get(rec.item_id)
            if not it:
                raise HTTPException(status_code=404, detail=f"PO item #{rec.item_id} not found.")
            remaining = it.quantity_ordered - it.quantity_received
            if rec.quantity_received > remaining:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot receive {rec.quantity_received} units; only {remaining} remaining on order.",
                )
            if rec.expiry_date <= today:
                raise HTTPException(status_code=400, detail="Cannot receive an already-expired medicine batch.")
            if rec.manufacture_date and rec.expiry_date <= rec.manufacture_date:
                raise HTTPException(status_code=400, detail="Expiry date must be after manufacture date.")
            bn = rec.batch_number.strip()
            if not bn:
                raise HTTPException(status_code=400, detail="Batch number cannot be empty.")
            dup = (
                db.query(MedicineBatch)
                .filter(
                    MedicineBatch.medicine_id == it.medicine_id,
                    MedicineBatch.branch_id == po.branch_id,
                    MedicineBatch.batch_number == bn,
                    MedicineBatch.status == "active",
                )
                .first()
            )
            if dup:
                raise HTTPException(
                    status_code=400,
                    detail=f"Batch '{bn}' already exists for this medicine at this branch. Use the supplier's exact batch number or correct the existing batch.",
                )

            med = db.query(Medicine).filter(Medicine.id == it.medicine_id).first()
            old_purchase_price = D(med.purchase_price) if med else Decimal("0")
            new_purchase_price = D(it.unit_cost)
            old_selling_price = D(med.selling_price) if med else Decimal("0")

            # Preserve per-batch selling price without ever overwriting historical batches!
            batch_sell = (
                money_round(D(rec.batch_selling_price))
                if rec.batch_selling_price is not None
                else (
                    money_round(D(rec.new_default_selling_price))
                    if (rec.update_default_selling_price and rec.new_default_selling_price is not None)
                    else old_selling_price
                )
            )

            it.quantity_received += rec.quantity_received
            it.batch_number = bn
            it.manufacture_date = rec.manufacture_date
            it.expiry_date = rec.expiry_date

            batch = MedicineBatch(
                medicine_id=it.medicine_id,
                branch_id=po.branch_id,
                supplier_id=po.supplier_id,
                purchase_order_id=po.id,
                batch_number=bn,
                manufacture_date=rec.manufacture_date,
                expiry_date=rec.expiry_date,
                quantity=rec.quantity_received,
                initial_quantity=rec.quantity_received,
                purchase_price=money_float(new_purchase_price),
                selling_price=money_float(batch_sell),
                status="active",
            )
            db.add(batch)
            db.flush()
            db.add(
                StockMovement(
                    medicine_id=it.medicine_id,
                    batch_id=batch.id,
                    branch_id=po.branch_id,
                    movement_type="purchase",
                    quantity_change=rec.quantity_received,
                    unit_cost=money_float(new_purchase_price),
                    reference_type="PO",
                    reference_id=po.id,
                    reason=f"Received {po.po_number} (Batch {batch.batch_number})",
                    user_id=current_user.id,
                )
            )
            received_total_value += money_round(D(rec.quantity_received) * new_purchase_price)

            # Detect purchase price change and preserve audit/decision metadata
            if med and new_purchase_price != old_purchase_price:
                margin_ratio = (old_selling_price / old_purchase_price) if old_purchase_price > Decimal("0") else Decimal("1.25")
                suggested_sell = money_round(new_purchase_price * margin_ratio)
                updated_default = False
                if rec.update_default_selling_price and has_role(current_user, "admin", "pharmacist"):
                    med.selling_price = money_float(D(rec.new_default_selling_price) if rec.new_default_selling_price is not None else suggested_sell)
                    updated_default = True
                price_changes.append(
                    {
                        "medicine_id": med.id,
                        "medicine_name_en": med.name_en,
                        "old_purchase_price": money_float(old_purchase_price),
                        "new_purchase_price": money_float(new_purchase_price),
                        "current_selling_price": money_float(old_selling_price),
                        "suggested_selling_price": money_float(suggested_sell),
                        "updated_default_selling_price": updated_default,
                        "batch_number": batch.batch_number,
                    }
                )

        all_fully_received = all(it.quantity_received >= it.quantity_ordered for it in po.items)
        po.status = "received" if all_fully_received else "partial"
        if all_fully_received:
            po.received_date = today

        sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).with_for_update().first()
        if sup:
            sup.balance_due = money_float(D(sup.balance_due) + received_total_value)

        log_audit(
            db,
            "PO_RECEIVED",
            "purchase_order",
            str(po.id),
            f"Received {po.po_number} ({po.status}, {float(received_total_value):.2f} EGP)",
            user=current_user,
        )
        db.commit()
        return {
            "status": po.status,
            "po_number": po.po_number,
            "received_value": money_float(received_total_value),
            "price_changes": price_changes,
        }


@router.post("/api/purchases/{po_id}/cancel")
def cancel_purchase_order(
    po_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
):
    with WRITE_LOCK:
        po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).with_for_update().first()
        if not po:
            raise HTTPException(status_code=404, detail="Purchase order not found.")
        _require_own_branch(current_user, po.branch_id)
        if po.status == "cancelled":
            raise HTTPException(status_code=400, detail="Purchase order is already cancelled.")
        if D(po.paid_amount) > Decimal("0"):
            raise HTTPException(
                status_code=409,
                detail=f"Cannot cancel PO {po.po_number}: {po.paid_amount:.2f} EGP was already paid to the supplier. Return the goods to the supplier instead so the credit is recorded.",
            )

        linked_batches = db.query(MedicineBatch).filter(MedicineBatch.purchase_order_id == po.id).all()
        for b in linked_batches:
            if b.quantity < b.initial_quantity:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot cancel PO {po.po_number}: batch {b.batch_number} already has sold/moved stock.",
                )
        reversed_val = Decimal("0")
        for b in linked_batches:
            reversed_val += money_round(D(b.quantity) * D(b.purchase_price))
            qty = b.quantity
            b.quantity = 0
            b.status = "returned"
            if qty > 0:
                db.add(
                    StockMovement(
                        medicine_id=b.medicine_id,
                        batch_id=b.id,
                        branch_id=b.branch_id,
                        movement_type="return_supplier",
                        quantity_change=-qty,
                        unit_cost=b.purchase_price,
                        reference_type="PO_CANCEL",
                        reference_id=po.id,
                        reason=f"Reversed due to cancellation of {po.po_number}",
                        user_id=current_user.id,
                    )
                )
        if reversed_val > Decimal("0"):
            sup = db.query(Supplier).filter(Supplier.id == po.supplier_id).with_for_update().first()
            if sup:
                sup.balance_due = money_float(max(Decimal("0"), D(sup.balance_due) - reversed_val))

        po.status = "cancelled"
        log_audit(db, "PO_CANCELLED", "purchase_order", str(po.id), f"Cancelled {po.po_number}", user=current_user, severity="warning")
        db.commit()
        return {"status": "cancelled", "reversed_value": money_float(reversed_val)}


@router.post("/api/suppliers/payments")
def record_supplier_payment(
    payload: SupplierPaymentIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    with WRITE_LOCK:
        sup = db.query(Supplier).filter(Supplier.id == payload.supplier_id).with_for_update().first()
        if not sup:
            raise HTTPException(status_code=404, detail="Supplier not found.")
        amt = money_round(D(payload.amount))
        if amt <= Decimal("0"):
            raise HTTPException(status_code=400, detail="Payment amount must be at least 0.01 EGP.")
        bal = D(sup.balance_due)
        if bal <= Decimal("0"):
            raise HTTPException(status_code=400, detail="This supplier has no outstanding balance to pay.")
        if amt > bal:
            raise HTTPException(status_code=400, detail=f"Payment exceeds supplier balance due ({sup.balance_due:.2f} EGP).")
        po = None
        if payload.purchase_order_id:
            po = db.query(PurchaseOrder).options(joinedload(PurchaseOrder.items)).filter(PurchaseOrder.id == payload.purchase_order_id).with_for_update(of=PurchaseOrder).first()
            if not po:
                raise HTTPException(status_code=404, detail="Purchase order not found.")
            if po.supplier_id != sup.id:
                raise HTTPException(status_code=400, detail="This purchase order belongs to a different supplier.")
            if po.status not in ("received", "partial"):
                raise HTTPException(status_code=400, detail=f"Cannot pay against purchase order {po.po_number}: nothing was received on it (status '{po.status}').")
            po_open = _po_received_value(po) - D(po.paid_amount)
            if amt > po_open:
                raise HTTPException(status_code=400, detail=f"Payment exceeds what is still owed on {po.po_number} ({float(max(po_open, Decimal('0'))):.2f} EGP). Pay on account without a PO for the rest.")

        pay_branch = payload.branch_id or current_user.branch_id
        if pay_branch is None:
            main_b = db.query(Branch).filter(Branch.is_main == True).first()
            pay_branch = main_b.id if main_b else None
        if pay_branch is not None and not db.query(Branch.id).filter(Branch.id == pay_branch).first():
            raise HTTPException(status_code=404, detail="Branch not found.")
        pay = SupplierPayment(
            branch_id=pay_branch,
            supplier_id=payload.supplier_id,
            purchase_order_id=payload.purchase_order_id,
            amount=money_float(amt),
            payment_method=payload.payment_method,
            reference_no=payload.reference_no,
            notes=payload.notes,
            paid_by=current_user.id,
        )
        db.add(pay)
        sup.balance_due = money_float(max(Decimal("0"), D(sup.balance_due) - amt))
        if po is not None:
            po.paid_amount = money_float(D(po.paid_amount) + amt)

        log_audit(db, "SUPPLIER_PAYMENT", "supplier", str(sup.id), f"Paid {float(amt):.2f} EGP to {sup.name_en}", user=current_user)
        db.commit()
        return {"status": "paid", "new_balance_due": sup.balance_due}


# =========================
# 8. CUSTOMER MANAGEMENT
# =========================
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



# =========================
# DELIVERY DRIVERS
# =========================
from pydantic import BaseModel as _BM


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
