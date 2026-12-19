"""Supplier price lists: what each supplier quotes per medicine, a cheapest-supplier comparison, and the cheapest quote
that reorder suggestions show next to the medicine's own purchase price. Nothing here changes stock, orders or balances."""
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import Medicine, Supplier, SupplierPrice, User
from app.models.base import local_now
from app.shared.services import D, money_float, tablet_cost
from app.shared.stock import tablets_per_box


def _row(p: SupplierPrice, with_medicine: bool = True) -> dict:
    return {
        "supplier_id": p.supplier_id,
        "supplier_name_en": p.supplier.name_en if p.supplier else "",
        "supplier_name_ar": p.supplier.name_ar if p.supplier else "",
        "medicine_id": p.medicine_id,
        # only the price-list screens show the name; asking for it costs one lazy load per row
        "medicine_name_en": (p.medicine.name_en if p.medicine else "") if with_medicine else "",
        "medicine_name_ar": (p.medicine.name_ar if p.medicine else "") if with_medicine else "",
        "unit_price": money_float(D(p.unit_price)),
        # the pack the box price is for, and the same money per tablet: a 24-tablet box at 30.00 is 1.2500 a tablet,
        # a 30-tablet box at 32.00 is 1.0667, so the dearer-looking box is 17% cheaper per tablet (#1740). Without
        # this the price list and the quote chips only ever compared boxes, and two pack sizes of one drug are two
        # unrelated catalogue rows.
        "tablets_per_box": tablets_per_box(p.medicine) if p.medicine is not None else None,
        "unit_price_per_tablet": tablet_cost(p.unit_price, p.medicine) if p.medicine is not None else None,
        "lead_days": p.lead_days,
        "min_order_qty": p.min_order_qty,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


def _supplier(db: Session, supplier_id: int) -> Supplier:
    sup = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if not sup:
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    return sup


def list_prices(db: Session, supplier_id: int) -> list:
    _supplier(db, supplier_id)
    rows = (
        db.query(SupplierPrice).options(joinedload(SupplierPrice.supplier), joinedload(SupplierPrice.medicine))
        .filter(SupplierPrice.supplier_id == supplier_id).all()
    )
    return sorted((_row(p) for p in rows), key=lambda r: (r["medicine_name_en"].lower(), r["medicine_id"]))


def upsert_prices(db: Session, current_user: User, supplier_id: int, payload) -> dict:
    with WRITE_LOCK:
        sup = _supplier(db, supplier_id)
        if not sup.is_active:
            raise ApiError(400, "supplier_inactive", "This supplier is inactive. Reactivate it before changing its prices.")
        ids = [p.medicine_id for p in payload.prices]
        if len(set(ids)) != len(ids):
            raise ApiError(400, "price_list_duplicate_medicine", "The same medicine appears twice in the price list.")
        found = {m.id for m in db.query(Medicine.id).filter(Medicine.id.in_(ids)).all()}
        missing = sorted(set(ids) - found)
        if missing:
            raise ApiError(404, "medicine_not_found", f"Medicine #{missing[0]} not found.")
        existing = {p.medicine_id: p for p in db.query(SupplierPrice).filter(SupplierPrice.supplier_id == supplier_id, SupplierPrice.medicine_id.in_(ids)).all()}
        created = updated = 0
        for it in payload.prices:
            row = existing.get(it.medicine_id)
            if row:
                row.unit_price, row.lead_days, row.min_order_qty = money_float(D(it.unit_price)), it.lead_days, it.min_order_qty
                row.updated_by, row.updated_at = current_user.id, local_now()
                updated += 1
            else:
                db.add(SupplierPrice(supplier_id=supplier_id, medicine_id=it.medicine_id, unit_price=money_float(D(it.unit_price)),
                                     lead_days=it.lead_days, min_order_qty=it.min_order_qty, updated_by=current_user.id))
                created += 1
        log_audit(db, "SUPPLIER_PRICES_SAVED", "supplier", str(supplier_id), f"{created} added, {updated} updated", user=current_user)
        db.commit()
        return {"supplier_id": supplier_id, "created": created, "updated": updated}


def delete_price(db: Session, current_user: User, supplier_id: int, medicine_id: int) -> dict:
    with WRITE_LOCK:
        _supplier(db, supplier_id)
        row = db.query(SupplierPrice).filter(SupplierPrice.supplier_id == supplier_id, SupplierPrice.medicine_id == medicine_id).first()
        if not row:
            raise ApiError(404, "supplier_price_not_found", "This supplier has no price for that medicine.")
        db.delete(row)
        log_audit(db, "SUPPLIER_PRICE_DELETED", "supplier", str(supplier_id), f"medicine #{medicine_id}", user=current_user)
        db.commit()
        return {"status": "deleted"}


def compare(db: Session, medicine_id: int) -> dict:
    """Quotes for one medicine from active suppliers, cheapest first (then shortest lead time)."""
    med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not med:
        raise ApiError(404, "medicine_not_found", "Medicine not found.")
    rows = (
        db.query(SupplierPrice).options(joinedload(SupplierPrice.supplier), joinedload(SupplierPrice.medicine))
        .join(Supplier, Supplier.id == SupplierPrice.supplier_id)
        .filter(SupplierPrice.medicine_id == medicine_id, Supplier.is_active == True)  # noqa: E712
        .all()
    )
    quotes = sorted((_row(p) for p in rows), key=lambda r: (r["unit_price"], r["lead_days"], r["supplier_id"]))
    return {"medicine_id": med.id, "medicine_name_en": med.name_en, "medicine_name_ar": med.name_ar,
            "purchase_price": money_float(D(med.purchase_price)), "quotes": quotes}


def best_quotes(db: Session, medicine_ids, with_medicine: bool = True) -> dict:
    """medicine_id -> cheapest active quote (a dict like a compare row), for reorder suggestions."""
    ids = list(medicine_ids)
    if not ids:
        return {}
    rows = (
        db.query(SupplierPrice).options(joinedload(SupplierPrice.supplier), joinedload(SupplierPrice.medicine))
        .join(Supplier, Supplier.id == SupplierPrice.supplier_id)
        .filter(SupplierPrice.medicine_id.in_(ids), Supplier.is_active == True)  # noqa: E712
        .all()
    )
    best: dict = {}
    for p in rows:
        key = (money_float(D(p.unit_price)), p.lead_days, p.supplier_id)
        if p.medicine_id not in best or key < best[p.medicine_id][0]:
            best[p.medicine_id] = (key, p)
    return {mid: _row(p, with_medicine) for mid, (_, p) in best.items()}
