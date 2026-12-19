"""Catalog import and official price-list update. Preview first (writes nothing), then apply the same file."""
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.core.security import get_current_user, require_roles
from app.models import User
from app.modules.catalog import price_change_guard
from app.modules.catalog.importing import service
from app.modules.catalog.importing.readers import MAX_FILE_BYTES, FileProblem
from app.modules.catalog.importing.schema import ImportOptions
from app.shared.services import get_settings_dict

router = APIRouter(prefix="/api/catalog", tags=["catalog-import"])

_CATALOG_ROLES = ["admin", "pharmacist", "inventory_manager"]
TEMPLATE_HEADERS = {
    "catalog": ["barcode", "gtin", "egs_code", "name_en", "name_ar", "brand_name", "active_ingredient", "category", "manufacturer",
                "dosage_form", "strength", "package_size", "strips_per_box", "tablets_per_strip", "requires_prescription",
                "official_price", "purchase_price", "selling_price", "min_stock",
                "quantity", "expiry_date", "batch_number"],
    "price_list": ["gtin", "barcode", "egs_code", "name_en", "strength", "dosage_form", "package_size", "manufacturer",
                   "official_price", "old_official_price", "effective_date"],
    # Egyptian Drug Authority registry export: Arabic-first registry columns. Header spellings match
    # the aliases EDA exports use, so a real registry file maps without renaming. Registry-only
    # columns (registration number, pharmacology) are ignored and listed as unrecognized.
    "eda_catalog": ["اسم المستحضر", "اسم المستحضر بالانجليزي", "المادة الفعالة", "الشركة المصنعة", "الشكل الدوائي",
                    "التركيز", "العبوة", "التصنيف", "سعر الجمهور الجديد"],
}


def _read_upload(file: UploadFile) -> bytes:
    data = file.file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    return data


def _price_limit(db: Session, asked: Optional[int]) -> int:
    """The limit this run holds prices to: the caller's own number, else the shop's setting."""
    return int(asked) if asked else int(price_change_guard.limit_pct(get_settings_dict(db)))


def _options(overwrite: bool, generate_missing_barcodes: bool, allow_large_price_changes: bool, max_price_change_pct: int,
             add_stock_to_existing: bool = False) -> ImportOptions:
    return ImportOptions(overwrite=overwrite, generate_missing_barcodes=generate_missing_barcodes,
                         allow_large_price_changes=allow_large_price_changes, max_price_change_pct=max_price_change_pct,
                         add_stock_to_existing=add_stock_to_existing)


def _kind(kind: str) -> str:
    if kind not in service.KINDS:
        raise HTTPException(status_code=404, detail="Unknown import kind. Use catalog, price-list, or eda-catalog.")
    return kind


def _file_error(e: FileProblem) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": e.code, "message": e.message})


@router.get("/import/template/{kind}")
def download_template(kind: str, current_user: User = Depends(get_current_user)):
    """Empty CSV with the right column names, for Excel (UTF-8 with BOM so Arabic opens correctly)."""
    kind = _kind(kind.replace("-", "_"))
    return Response(content=service.template_csv(TEMPLATE_HEADERS[kind]), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_{kind}_template.csv"})


@router.post("/import/{kind}/preview", dependencies=[Depends(export_guard_dependency)])
def preview_import(
    kind: str,
    file: UploadFile = File(...),
    overwrite: bool = Form(False),
    generate_missing_barcodes: bool = Form(False),
    allow_large_price_changes: bool = Form(False),
    # Unset means the shop's own limit (the `max_price_change_pct` setting, 25% by default) - the same number the
    # medicine form enforces on a manual edit, so an import cannot be the looser of the two (#1969, #1973).
    max_price_change_pct: Optional[int] = Form(None, ge=1, le=1000),
    add_stock_to_existing: bool = Form(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CATALOG_ROLES)),
):
    kind = _kind(kind.replace("-", "_"))
    data = _read_upload(file)
    try:
        return service.analyze(db, data, file.filename or "", kind,
                               _options(overwrite, generate_missing_barcodes, allow_large_price_changes, _price_limit(db, max_price_change_pct),
                                    add_stock_to_existing))
    except FileProblem as e:
        raise _file_error(e)


@router.post("/import/{kind}/apply", dependencies=[Depends(export_guard_dependency)])
def apply_import(
    kind: str,
    file: UploadFile = File(...),
    expected_sha256: str = Form(..., min_length=64, max_length=64),
    source_label: str = Form("", max_length=160),
    overwrite: bool = Form(False),
    generate_missing_barcodes: bool = Form(False),
    allow_large_price_changes: bool = Form(False),
    # Unset means the shop's own limit (the `max_price_change_pct` setting, 25% by default) - the same number the
    # medicine form enforces on a manual edit, so an import cannot be the looser of the two (#1969, #1973).
    max_price_change_pct: Optional[int] = Form(None, ge=1, le=1000),
    add_stock_to_existing: bool = Form(False),
    confirm_duplicate: bool = Form(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CATALOG_ROLES)),
):
    """Needs the `file_sha256` the preview returned: the file that was reviewed is the file that is written."""
    kind = _kind(kind.replace("-", "_"))
    data = _read_upload(file)
    try:
        return service.apply(db, data, file.filename or "", kind,
                             _options(overwrite, generate_missing_barcodes, allow_large_price_changes, _price_limit(db, max_price_change_pct),
                                    add_stock_to_existing),
                             current_user, expected_sha256, source_label, confirm_duplicate)
    except FileProblem as e:
        raise _file_error(e)
    except service.ApplyRefused as e:
        raise HTTPException(status_code=409, detail={"code": e.code, "message": e.message})


@router.get("/import/runs")
def list_runs(
    kind: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CATALOG_ROLES)),
):
    return service.list_runs(db, kind.replace("-", "_") if kind else None, limit)


@router.get("/import/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_roles(_CATALOG_ROLES))):
    run = service.get_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Import run not found.")
    return service.run_to_dict(run, with_summary=True)


@router.get("/medicines/{medicine_id}/price-history")
def price_history(
    medicine_id: int,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CATALOG_ROLES)),
):
    """Official and selling price changes made by imports, newest first."""
    rows = service.price_history(db, medicine_id, limit)
    if rows is None:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    return rows
