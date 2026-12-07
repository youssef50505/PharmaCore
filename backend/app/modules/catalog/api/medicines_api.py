"""HTTP adapters for the medicine catalogue. Business rules and persistence live in medicines_service."""
from typing import Optional

from fastapi import APIRouter, Depends, File, Header, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.schemas import BatchCreate, BatchExpiryCorrect, MedicineCreate, MedicineUpdate
from app.core.access import require_page_roles
from app.core.security import get_current_user, require_roles
from app.modules.catalog import medicines_service

router = APIRouter()
_MANAGE_ROLES = ["admin", "pharmacist", "inventory_manager"]
# Delivery has no medicines page; it must not read the catalogue, costs or stock history.
_READ_ROLES = ["admin", "pharmacist", "inventory_manager", "assistant", "cashier", "shift_manager"]


@router.get("/api/medicines")
def list_medicines(
    response: Response,
    search: str = Query(default=""),
    category: str = Query(default=""),
    dosage_form: str = Query(default=""),
    branch_id: Optional[int] = Query(default=None),
    include_inactive: bool = Query(default=False),
    low_stock_only: bool = Query(default=False),
    packaging_unconfirmed: bool = Query(default=False),
    supplier_id: Optional[int] = Query(default=None),
    limit: int = Query(default=medicines_service.MEDICINES_DEFAULT_LIMIT, ge=1, le=medicines_service.MEDICINES_MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_READ_ROLES)),
):
    items, total = medicines_service.list_medicines(
        db, current_user, search, category, dosage_form, branch_id, include_inactive, low_stock_only, limit, offset,
        packaging_unconfirmed=packaging_unconfirmed,
        supplier_id=supplier_id,
    )
    response.headers["X-Total-Count"] = str(total)
    return items


@router.post("/api/medicines/confirm-packaging")
def confirm_packaging_bulk(
    search: str = Query(default=""),
    category: str = Query(default=""),
    dosage_form: str = Query(default=""),
    supplier_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    """Confirm the packaging of exactly the rows the screen is filtered to (#1868). No filter, no confirmation."""
    return medicines_service.confirm_packaging_bulk(db, current_user, search, category, dosage_form, supplier_id)


@router.post("/api/medicines/{medicine_id}/confirm-packaging")
def confirm_packaging(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    """A person looked at the pack: 1 strip of 1 tablet is the real packaging, not a missing column (#1868)."""
    return medicines_service.confirm_packaging(db, current_user, medicine_id)


@router.get("/api/medicines/{medicine_id}/image")
def get_medicine_image(medicine_id: int, db: Session = Depends(get_db)):
    content, mime = medicines_service.get_medicine_image(db, medicine_id)
    return Response(content=content, media_type=mime, headers={"Cache-Control": "public, max-age=86400"})


@router.put("/api/medicines/{medicine_id}/image")
def set_medicine_image(
    medicine_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    return medicines_service.set_medicine_image(db, current_user, medicine_id, payload)


@router.delete("/api/medicines/{medicine_id}/image")
def delete_medicine_image(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    return medicines_service.delete_medicine_image(db, current_user, medicine_id)


@router.get("/api/medicines/barcode/{barcode}")
def lookup_medicine_by_barcode(
    barcode: str,
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    # The Studio page's own lookup: the owner's page:barcodes deny must close it too,
    # not just hide the menu entry (same class as the suppliers gate fix #529).
    current_user: User = Depends(require_page_roles("barcodes", _READ_ROLES)),
):
    return medicines_service.lookup_medicine_by_barcode(db, current_user, barcode, branch_id)


@router.get("/api/medicines/export/csv")
def export_medicines_csv(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_READ_ROLES)),
):
    content = medicines_service.export_medicines_csv(db, current_user)
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=medicines_catalog.csv"},
    )


@router.post("/api/medicines/import/csv")
async def import_medicines_csv(
    file: UploadFile = File(...),
    add_stock_to_existing: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await file.read(256 * 1024)
        if not chunk:
            break
        size += len(chunk)
        medicines_service.ensure_csv_import_size(size)
        chunks.append(chunk)
    return medicines_service.import_medicines_csv(db, current_user, b"".join(chunks), add_stock_to_existing)


@router.post("/api/medicines")
def create_medicine(
    payload: MedicineCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    return medicines_service.create_medicine(db, current_user, payload)


@router.put("/api/medicines/{medicine_id}")
def update_medicine(
    medicine_id: int,
    payload: MedicineUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
    if_match: Optional[str] = Header(default=None),
):
    return medicines_service.update_medicine(db, current_user, medicine_id, payload, if_match)


@router.delete("/api/medicines/{medicine_id}")
def deactivate_medicine(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
    if_match: Optional[str] = Header(default=None),
):
    return medicines_service.deactivate_medicine(db, current_user, medicine_id, if_match)


@router.post("/api/medicines/batches")
def add_medicine_batch(
    payload: BatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    return medicines_service.add_medicine_batch(db, current_user, payload)


@router.patch("/api/medicines/batches/{batch_id}")
def correct_batch_expiry(
    batch_id: int,
    payload: BatchExpiryCorrect,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_MANAGE_ROLES)),
):
    return medicines_service.correct_batch_expiry(db, current_user, batch_id, payload)


@router.get("/api/medicines/{medicine_id}/history")
def medicine_history(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_READ_ROLES)),
):
    return medicines_service.medicine_history(db, current_user, medicine_id)
