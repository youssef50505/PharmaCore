from datetime import date, timedelta
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import and_, func, update
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.database import WRITE_LOCK, get_db
from app.models import Expense, Medicine, MedicineBatch, StockMovement, Supplier, User
from app.core.permissions import can_see_profit, permissions_for
from app.schemas import StockAdjustmentIn, StocktakeItemIn
from app.core.security import get_current_user, in_own_branch, log_audit, require_roles
from app.shared.services import D, get_settings_dict, money_float, money_round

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
    batch_cond = and_(
        MedicineBatch.medicine_id == Medicine.id,
        MedicineBatch.status == "active",
        MedicineBatch.expiry_date > today,
        *([MedicineBatch.branch_id == branch_id] if branch_id else []),
    )
    avail_expr = func.coalesce(func.sum(MedicineBatch.quantity), 0)
    rows = (
        db.query(
            Medicine.id,
            Medicine.name_en,
            Medicine.name_ar,
            Medicine.barcode,
            Medicine.min_stock,
            Medicine.purchase_price,
            avail_expr.label("available"),
        )
        .outerjoin(MedicineBatch, batch_cond)
        .filter(Medicine.is_active == True)
        .group_by(
            Medicine.id,
            Medicine.name_en,
            Medicine.name_ar,
            Medicine.barcode,
            Medicine.min_stock,
            Medicine.purchase_price,
        )
        .having(avail_expr <= Medicine.min_stock)
        .order_by(Medicine.id.asc())
        .all()
    )
    suggestions = []
    for r in rows:
        available = int(r.available or 0)
        suggested_qty = max(r.min_stock * 2 - available, 10)
        suggestions.append(
            {
                "medicine_id": r.id,
                "name_en": r.name_en,
                "name_ar": r.name_ar,
                "barcode": r.barcode,
                "available_quantity": available,
                "min_stock": r.min_stock,
                "suggested_order_qty": suggested_qty,
                "estimated_cost": money_float(D(suggested_qty) * D(r.purchase_price)),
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


@router.get("/api/expirations")
def list_expirations(
    response: Response,
    branch_id: Optional[int] = Query(default=None),
    limit: Optional[int] = Query(default=None, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    days: Optional[int] = Query(default=None, ge=0, le=3650),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("expirations")),
):
    today = clock.today()
    base_q = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0)
    if branch_id:
        base_q = base_q.filter(MedicineBatch.branch_id == branch_id)
    if days is not None:
        base_q = base_q.filter(MedicineBatch.expiry_date <= today + timedelta(days=days))

    total = base_q.count()
    response.headers["X-Total-Count"] = str(total)

    q = (
        base_q.options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch), joinedload(MedicineBatch.supplier))
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if offset:
        q = q.offset(offset)
    if limit is not None:
        q = q.limit(limit)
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
