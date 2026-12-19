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
from app.modules.catalog.controlled_register import (  # noqa: F401  (moved out; these names stay importable here)
    MOVEMENT_LABELS,
    KIND_AR,
    CLASS_AR,
    _register_query,
    _unknown_unit_rows,
    _entry_dict,
    _entries_for_keys,
    _mask_national_id
)

def _export_headers(ar: bool) -> list[str]:
    """The CSV header row, in the language the inspector asked for."""
    if ar:
        return ["التاريخ", "الدواء", "الجدول", "الحركة", "الكمية (أقراص)", "الرصيد بعد الحركة (أقراص)", "رقم الروشتة", "اسم المريض",
                "الرقم القومي للمريض", "اسم الطبيب", "رخصة الطبيب", "الفرع", "السبب", "بدون بيانات روشتة"]
    return ["Date", "Medicine", "Class", "Movement", "Qty (tablets)", "Balance after (tablets)", "Prescription no", "Patient name",
            "Patient national ID", "Prescriber name", "Prescriber license", "Branch", "Reason", "Missing prescription"]


def _export_row(e: dict, ar: bool, branch_names: dict) -> list:
    """One register entry as the cells an inspector reads, in the requested language."""
    return [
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


def _csv_bytes(headers: list[str], rows: list[list]) -> bytes:
    """The file itself: a UTF-8 BOM so Excel opens the Arabic, every cell quoted, an inner quote doubled."""
    lines = [",".join('"' + str(sanitize_csv_cell(h)).replace('"', '""') + '"' for h in headers)]
    for r in rows:
        lines.append(",".join('"' + str(sanitize_csv_cell(c)).replace('"', '""') + '"' for c in r))
    return ("\ufeff" + "\n".join(lines)).encode("utf-8")


def export_register_rows(medicine_id: Optional[int], branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date],
                        missing_only: bool, lang: str, request: Request, db: Session, current_user: User) -> Response:
    """The register as a CSV an inspector can open: the rows the register shows, in the asked-for language."""
    ar = lang == "ar"
    entries = register_export_rows(db, current_user, medicine_id, branch_id, date_from, date_to, missing_only)
    branch_names = {b.id: (b.name_ar or b.name_en) if lang == "ar" else b.name_en for b in db.query(Branch).all()}  # an inspector reads a name, not an id
    log_audit(db, "CONTROLLED_REGISTER_EXPORTED", "controlled_register", "",
              f"{current_user.username} exported the controlled register: {len(entries)} rows", user=current_user, request=request)
    db.commit()
    headers = _export_headers(ar)
    rows = [_export_row(e, ar, branch_names) for e in entries]
    if not rows:
        rows = [["لا توجد حركات في الفترة دي" if ar else "No movements in this period"] + [""] * (len(headers) - 1)]
    return Response(
        content=_csv_bytes(headers, rows),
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
        raise ApiError(400, "medicine_not_in_sale", "This medicine is not on that sale.")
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
