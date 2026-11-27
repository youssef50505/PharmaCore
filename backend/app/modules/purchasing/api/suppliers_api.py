from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok, make_etag
from app.core.database import WRITE_LOCK, get_db
from app.models import (
    Branch,
    Medicine,
    MedicineBatch,
    PurchaseOrder,
    PurchaseOrderItem,
    StockMovement,
    Supplier,
    SupplierCreditNote,
    SupplierPayment,
    User,
)
from app.core.permissions import has_role
from app.schemas import SupplierCreate, SupplierPaymentIn, SupplierReturnIn, SupplierUpdate
from app.core.security import log_audit, require_roles
from app.shared.services import D, money_float, money_round, next_sequence_number
from app.modules.inventory.api.inventory_api import require_page
from app.modules.purchasing.api.purchases_api import _po_received_value

router = APIRouter()

_SUPPLIER_EDITABLE = ("name_en", "name_ar", "contact_person", "phone", "email", "address", "tax_id", "payment_terms")


def supplier_etag(s) -> str:
    return make_etag(s, _SUPPLIER_EDITABLE)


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
        log_audit(
            db,
            "SUPPLIER_RETURN",
            "supplier",
            str(sup.id),
            f"{cn.credit_number}: {payload.quantity} units of batch {batch.batch_number}, credit {float(amount):.2f} EGP",
            user=current_user,
            severity="warning",
        )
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
    notes = (
        db.query(SupplierCreditNote)
        .filter(SupplierCreditNote.supplier_id == supplier_id)
        .order_by(SupplierCreditNote.created_at.desc(), SupplierCreditNote.id.desc())
        .all()
    )
    out = []
    for n in notes:
        med = db.query(Medicine).filter(Medicine.id == n.medicine_id).first() if n.medicine_id else None
        out.append({
            "id": n.id,
            "credit_number": n.credit_number,
            "quantity": n.quantity,
            "amount": money_float(D(n.amount)),
            "applied_amount": money_float(D(n.applied_amount)),
            "unapplied_credit": money_float(D(n.amount) - D(n.applied_amount)),
            "reason": n.reason,
            "medicine_name_en": med.name_en if med else "",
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
