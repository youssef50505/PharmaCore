"""Controlled-drug register (narcotic and psychotropic medicines).

A medicine with `controlled_class` set is kept in the register. Its entries are the stock movements that already
exist (receipts, sales, returns, counts, adjustments), with a running balance per branch; a sale entry also shows
who it was dispensed to when the sale was recorded with `record_dispensing`. Nothing here blocks a sale: capture and
enforcement at the till belong to the POS. This module only records and reports.
"""
from datetime import date, datetime, time, timedelta
from typing import Optional

from fastapi import Request, Response
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.permissions import role_of
from app.core.security import in_own_branch, log_audit
from app.models import Branch, ControlledDispensing, Medicine, Sale, SaleItem, StockMovement, User
from app.shared.services import sanitize_csv_cell

MOVEMENT_LABELS = {
    "purchase": "receipt", "return_supplier": "supplier_return", "sale": "sale", "refund": "customer_return",
    "stocktake": "count", "adjustment_in": "adjustment", "adjustment_out": "adjustment", "disposal": "disposal", "damage": "damage",
    "transfer_in": "transfer_in", "transfer_out": "transfer_out",
}


KIND_AR = {"receipt": "استلام", "supplier_return": "مرتجع مورد", "sale": "بيع", "customer_return": "مرتجع عميل",
           "count": "جرد", "adjustment": "تسوية", "disposal": "إتلاف", "damage": "تالف", "transfer_in": "تحويل وارد", "transfer_out": "تحويل صادر"}
CLASS_AR = {"narcotic": "مخدر", "psychotropic": "مؤثر عقلي"}


def export_register_rows(medicine_id: Optional[int], branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date],
                        missing_only: bool, lang: str, request: Request, db: Session, current_user: User) -> Response:
    ar = lang == "ar"
    entries = register_export_rows(db, current_user, medicine_id, branch_id, date_from, date_to, missing_only)
    branch_names = {b.id: (b.name_ar or b.name_en) if lang == "ar" else b.name_en for b in db.query(Branch).all()}  # an inspector reads a name, not an id
    log_audit(db, "CONTROLLED_REGISTER_EXPORTED", "controlled_register", "",
              f"{current_user.username} exported the controlled register: {len(entries)} rows", user=current_user, request=request)
    db.commit()
    headers = (["التاريخ", "الدواء", "الجدول", "الحركة", "الكمية (أقراص)", "الرصيد بعد الحركة (أقراص)", "رقم الروشتة", "اسم المريض",
                "الرقم القومي للمريض", "اسم الطبيب", "رخصة الطبيب", "الفرع", "السبب", "بدون بيانات روشتة"]
               if ar else
               ["Date", "Medicine", "Class", "Movement", "Qty (tablets)", "Balance after (tablets)", "Prescription no", "Patient name",
                "Patient national ID", "Prescriber name", "Prescriber license", "Branch", "Reason", "Missing prescription"])
    rows = [
        [
            (e["at"] or "").replace("T", " "),
            e["medicine_name_ar"] if ar else e["medicine_name_en"],
            (CLASS_AR.get(e["controlled_class"], e["controlled_class"]) if ar else e["controlled_class"]),
            (KIND_AR.get(e["kind"], e["kind"]) if ar else e["kind"]),
            e["quantity_change"],
            e["balance_after"],
            e["prescription_no"] or "",
            e["patient_name"] or "",
            e["patient_national_id"] or "",
            e["prescriber_name"] or "",
            e["prescriber_license"] or "",
            branch_names.get(e["branch_id"], e["branch_id"]) if e["branch_id"] is not None else "",
            e["reason"] or "",
            ("نعم" if ar else "Yes") if e["missing_prescription"] else ("لا" if ar else "No"),
        ]
        for e in entries
    ]
    if not rows:
        rows = [["لا توجد حركات في الفترة دي" if ar else "No movements in this period"] + [""] * (len(headers) - 1)]
    lines = [",".join('"' + str(sanitize_csv_cell(h)).replace('"', '""') + '"' for h in headers)]
    for r in rows:
        lines.append(",".join('"' + str(sanitize_csv_cell(c)).replace('"', '""') + '"' for c in r))
    data = ("\ufeff" + "\n".join(lines)).encode("utf-8")
    return Response(
        content=data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=pharmacore_controlled_register.csv"},
    )


def record_dispensing(payload, db: Session, current_user: User) -> dict:
    med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
    if not med:
        raise ApiError(404, "medicine_not_found", "Medicine not found.")
    if not med.controlled_class:
        raise ApiError(400, "medicine_not_controlled", "This medicine is not marked as a controlled drug.")
    sale = db.query(Sale).filter(Sale.id == payload.sale_id).first()
    if not sale or not in_own_branch(current_user, sale.branch_id):
        raise ApiError(404, "sale_not_found", "Sale not found.")
    if not db.query(SaleItem.id).filter(SaleItem.sale_id == sale.id, SaleItem.medicine_id == med.id).first():
        raise ApiError(
            400,
            "medicine_not_in_sale",
            "الصنف ده مش على الفاتورة دي: راجع الفاتورة أو ضيف الصنف الأول. "
            "(This medicine is not on that sale.)",
        )
    if db.query(ControlledDispensing.id).filter(ControlledDispensing.sale_id == sale.id, ControlledDispensing.medicine_id == med.id).first():
        raise ApiError(400, "dispensing_already_recorded", "The prescription details for this sale and medicine are already recorded.")
    row = ControlledDispensing(
        sale_id=sale.id, medicine_id=med.id, prescription_no=payload.prescription_no.strip(),
        patient_name=payload.patient_name.strip(), patient_national_id=payload.patient_national_id,
        prescriber_name=payload.prescriber_name.strip(), prescriber_license=payload.prescriber_license.strip(),
        created_by=current_user.id,
    )
    db.add(row)
    log_audit(db, "CONTROLLED_DISPENSED", "sale", str(sale.id), f"{med.name_en} ({med.controlled_class}) prescription {row.prescription_no}", user=current_user, severity="warning")
    try:
        db.commit()
    except IntegrityError:  # two devices recorded the same sale and medicine at the same moment
        db.rollback()
        raise ApiError(400, "dispensing_already_recorded", "The prescription details for this sale and medicine are already recorded.")
    return {"id": row.id, "sale_id": sale.id, "medicine_id": med.id}


def _mask_national_id(value: Optional[str]) -> Optional[str]:
    """Last four digits only: enough to tell two patients apart, not enough to identify one."""
    if not value:
        return value
    return "*" * max(len(value) - 4, 0) + value[-4:]


def _register_query(db: Session, current_user: User, medicine_id: Optional[int], branch_id: Optional[int],
                    date_from: Optional[date], date_to: Optional[date], missing_only: bool):
    """The period's controlled movements with running balances as one query, oldest first (viewer and export share it).

    Returns (meds by id, base query of (movement_id, balance_after), the windowed subquery); meds is empty when no
    controlled medicine exists.
    """
    if date_from and date_to and date_from > date_to:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if date_from and date_to and (date_to - date_from).days > 731:
        raise ApiError(400, "date_range_too_long", "Period too long (max 2 years)")
    meds = db.query(Medicine).filter(Medicine.controlled_class != "")
    if medicine_id:
        meds = meds.filter(Medicine.id == medicine_id)
    meds = {m.id: m for m in meds.all()}
    if not meds:
        return {}, None, None
    # A row the base-unit migration could not classify (units_per_box NULL) has an unknown unit: it stays out of the
    # tablet numbers and out of the running balance rather than being labelled tablets or converted with today's pack.
    q = db.query(StockMovement).filter(StockMovement.medicine_id.in_(meds), StockMovement.units_per_box.isnot(None))
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    if not in_own_branch(current_user, None):
        # everyone but the owner sees his own branch only; an account tied to no branch sees nothing (never every branch)
        if current_user.branch_id is None:
            return {}, None, None
        q = q.filter(StockMovement.branch_id == current_user.branch_id)
    # The running balance is a window sum over the whole history of each (medicine, branch); the date filter, the
    # count and the page are applied on top of it in SQL so only one page of rows is ever loaded.
    running = func.sum(StockMovement.quantity_change).over(
        partition_by=(StockMovement.medicine_id, StockMovement.branch_id),
        order_by=(StockMovement.created_at.asc(), StockMovement.id.asc()),
    ).label("balance_after")
    inner = q.with_entities(StockMovement.id.label("mid"), StockMovement.created_at.label("cat"), running).subquery()
    lo = datetime.combine(date_from, time.min) if date_from else None
    # date.max + 1 day overflows (500); the last representable day has no upper bound to apply
    hi = datetime.combine(date_to + timedelta(days=1), time.min) if date_to and date_to < date.max else None
    flt = []
    if lo is not None:
        flt.append(inner.c.cat >= lo)
    if hi is not None:
        flt.append(inner.c.cat < hi)
    base = db.query(inner.c.mid, inner.c.balance_after).join(StockMovement, StockMovement.id == inner.c.mid).filter(*flt)
    # A medicine flagged as controlled after it had already been selling: the register starts at the flag, because the
    # sales made before it were ordinary sales, not dispensing, and listing them flags each one "missing prescription".
    # Filtered OUTSIDE the windowed subquery like the date window, so the running balance still accumulates over the
    # full history and the last balance keeps tying to the stock on hand.
    since = {mid: m.controlled_since for mid, m in meds.items() if m.controlled_since}
    if since:
        base = base.filter(or_(
            StockMovement.medicine_id.notin_(list(since)),
            *[and_(StockMovement.medicine_id == mid, inner.c.cat >= ts) for mid, ts in since.items()],
        ))
    if missing_only:
        # Sale rows that left stock with no dispensing recorded. Filtered OUTSIDE the windowed subquery: the
        # running balance must accumulate over full history before any row is dropped.
        disp_exists = db.query(ControlledDispensing.id).filter(
            ControlledDispensing.sale_id == StockMovement.reference_id,
            ControlledDispensing.medicine_id == StockMovement.medicine_id,
        ).exists()
        base = base.filter(StockMovement.reference_type == "SALE", StockMovement.quantity_change < 0, ~disp_exists)
    return meds, base, inner


def _unknown_unit_rows(db: Session, current_user: User, meds: dict, medicine_id: Optional[int],
                       branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date]):
    """The rows the register cannot place, in the same scope as its entries: (count, up to 100 ids)."""
    q = db.query(StockMovement.id).filter(StockMovement.medicine_id.in_(meds), StockMovement.units_per_box.is_(None))
    if branch_id:
        q = q.filter(StockMovement.branch_id == branch_id)
    if not in_own_branch(current_user, None):
        q = q.filter(StockMovement.branch_id == current_user.branch_id)
    if date_from:
        q = q.filter(StockMovement.created_at >= datetime.combine(date_from, time.min))
    if date_to and date_to < date.max:
        q = q.filter(StockMovement.created_at < datetime.combine(date_to + timedelta(days=1), time.min))
    since = {mid: m.controlled_since for mid, m in meds.items() if m.controlled_since}
    if since:
        q = q.filter(or_(StockMovement.medicine_id.notin_(list(since)),
                         *[and_(StockMovement.medicine_id == mid, StockMovement.created_at >= ts)
                           for mid, ts in since.items()]))
    ids = [i for (i,) in q.order_by(StockMovement.id.asc()).limit(100).all()]
    return len(ids), ids


def _entry_dict(mv, bal, med, d, mask_id: bool) -> dict:
    """One register row. `mask_id` hides the patient's full national ID from roles that count stock but never dispense."""
    return {
        "movement_id": mv.id,
        "at": mv.created_at.isoformat() if mv.created_at else None,
        "medicine_id": med.id,
        "medicine_name_en": med.name_en,
        "medicine_name_ar": med.name_ar,
        "controlled_class": med.controlled_class,
        "branch_id": mv.branch_id,
        "batch_id": mv.batch_id,
        "kind": MOVEMENT_LABELS.get(mv.movement_type, mv.movement_type),
        "quantity_change": mv.quantity_change,  # tablets, the smallest sellable unit
        "unit": "tablet",
        "units_per_box": mv.units_per_box,
        "balance_after": bal,
        "reference_type": mv.reference_type,
        "reference_id": mv.reference_id,
        "reason": mv.reason,
        "prescription_no": d.prescription_no if d else None,
        "patient_name": d.patient_name if d else None,
        "patient_national_id": (_mask_national_id(d.patient_national_id) if mask_id else d.patient_national_id) if d else None,
        "prescriber_name": d.prescriber_name if d else None,
        "prescriber_license": d.prescriber_license if d else None,
        "missing_prescription": bool(mv.reference_type == "SALE" and mv.quantity_change < 0 and d is None),
    }


def _entries_for_keys(db: Session, current_user: User, meds: dict, keys: list) -> list:
    """Resolve (movement_id, balance) keys into full register rows, dispensing details included."""
    bal_by_id = {k: b for k, b in keys}
    mvs = {m.id: m for m in db.query(StockMovement).filter(StockMovement.id.in_(list(bal_by_id))).all()} if bal_by_id else {}
    page = [(mvs[k], int(bal_by_id[k])) for k, _ in keys if k in mvs]
    sale_ids = {mv.reference_id for mv, _ in page if mv.reference_type == "SALE" and mv.reference_id}
    disp = {}
    if sale_ids:
        for d in db.query(ControlledDispensing).filter(ControlledDispensing.sale_id.in_(sale_ids)).all():
            disp[(d.sale_id, d.medicine_id)] = d
    # the inventory manager counts stock and does not dispense: he sees the movements, not the patient's full national ID
    mask_id = role_of(current_user) == "inventory_manager"
    out = []
    for mv, bal in page:
        d = disp.get((mv.reference_id, mv.medicine_id)) if mv.reference_type == "SALE" else None
        out.append(_entry_dict(mv, bal, meds[mv.medicine_id], d, mask_id))
    return out


def register(db: Session, current_user: User, medicine_id: Optional[int], branch_id: Optional[int],
             date_from: Optional[date], date_to: Optional[date], limit: int, offset: int, missing_only: bool = False) -> dict:
    """Entries oldest first with the balance after each one (per medicine and branch, from the start of history)."""
    meds, base, inner = _register_query(db, current_user, medicine_id, branch_id, date_from, date_to, missing_only)
    if not meds:
        return {"total": 0, "entries": [], "unknown_unit_rows": 0, "unknown_unit_row_ids": []}
    total = base.count()
    keys = (base.order_by(inner.c.cat.asc(), inner.c.mid.asc()).offset(offset).limit(limit).all())
    unknown, unknown_ids = _unknown_unit_rows(db, current_user, meds, medicine_id, branch_id, date_from, date_to)
    return {"total": total, "entries": _entries_for_keys(db, current_user, meds, keys),
            # rows whose unit is unknown: kept out of every balance above, reported here instead
            "unknown_unit_rows": unknown, "unknown_unit_row_ids": unknown_ids}


def register_export_rows(db: Session, current_user: User, medicine_id: Optional[int], branch_id: Optional[int],
                         date_from: Optional[date], date_to: Optional[date], missing_only: bool = False) -> list:
    """Every filtered register entry without pagination, for the CSV export inspectors ask for."""
    meds, base, inner = _register_query(db, current_user, medicine_id, branch_id, date_from, date_to, missing_only)
    if not meds:
        return []
    keys = (base.order_by(inner.c.cat.asc(), inner.c.mid.asc()).all())
    return _entries_for_keys(db, current_user, meds, keys)
