"""Controlled-drug register routes: the logic lives in `app.modules.catalog.controlled_service`."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.core.security import log_audit, require_roles
from app.models import Branch, User
from app.modules.catalog import controlled_service
from app.schemas import ControlledDispensingIn
from app.shared.pagination import MAX_LIMIT
from app.shared.services import sanitize_csv_cell

router = APIRouter()

KIND_AR = {"receipt": "استلام", "supplier_return": "مرتجع مورد", "sale": "بيع", "customer_return": "مرتجع عميل",
           "count": "جرد", "adjustment": "تسوية", "disposal": "إتلاف", "damage": "تالف", "transfer_in": "تحويل وارد", "transfer_out": "تحويل صادر"}
CLASS_AR = {"narcotic": "مخدر", "psychotropic": "مؤثر عقلي"}


@router.get("/api/controlled/register")
def controlled_register(
    medicine_id: Optional[int] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    missing_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    """Every movement of controlled medicines with the running balance; sale entries carry the prescription details."""
    return controlled_service.register(db, current_user, medicine_id, branch_id, date_from, date_to, limit, offset, missing_only)


@router.get("/api/controlled/register/export")
def export_controlled_register(
    medicine_id: Optional[int] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    missing_only: bool = Query(default=False),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
    _guard: None = Depends(export_guard_dependency),
):
    """Download the register (same filters as the viewer) as a CSV for inspectors; the download itself is audited."""
    ar = lang == "ar"
    entries = controlled_service.register_export_rows(db, current_user, medicine_id, branch_id, date_from, date_to, missing_only)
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


@router.post("/api/controlled/dispensing")
def record_dispensing(
    payload: ControlledDispensingIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist"])),
):
    """Record who a controlled medicine on a sale was dispensed to and the prescription it came with."""
    return controlled_service.record_dispensing(payload, db, current_user)
