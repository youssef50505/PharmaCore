"""Customers / suppliers migration import: preview first (writes nothing), then apply the same file."""
import csv
import io

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.core.security import get_current_user, require_roles
from app.models import CatalogImportRun, User
from app.modules.contacts import import_service as service
from app.modules.contacts.importing import FileProblem, MAX_FILE_BYTES

router = APIRouter(prefix="/api/contacts", tags=["contacts-import"])

_CONTACTS_ROLES = ["admin", "pharmacist"]
TEMPLATE_HEADERS = {
    "customers": ["name_en", "name_ar", "phone", "email", "address", "allergies", "chronic_conditions", "notes"],
    "suppliers": ["name_en", "name_ar", "contact_person", "phone", "email", "address", "tax_id", "payment_terms", "notes"],
}


def _read_upload(file: UploadFile) -> bytes:
    data = file.file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"The file is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB.")
    return data


def _kind(kind: str) -> str:
    kind = kind.replace("-", "_")
    if kind not in service.KINDS:
        raise HTTPException(status_code=404, detail="Unknown import kind. Use customers or suppliers.")
    return kind


def _file_error(e: FileProblem) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": e.code, "message": e.message})


@router.get("/import/template/{kind}")
def download_template(kind: str, current_user: User = Depends(get_current_user)):
    """Empty CSV with the right column names, for Excel (UTF-8 with BOM so Arabic opens correctly)."""
    kind = _kind(kind)
    buf = io.StringIO()
    csv.writer(buf).writerow(TEMPLATE_HEADERS[kind])
    return Response(content=buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_{kind}_template.csv"})


@router.post("/import/{kind}/preview", dependencies=[Depends(export_guard_dependency)])
def preview_import(
    kind: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CONTACTS_ROLES)),
):
    data = _read_upload(file)
    try:
        return service.analyze(db, data, file.filename or "", _kind(kind))
    except FileProblem as e:
        raise _file_error(e)


@router.post("/import/{kind}/apply", dependencies=[Depends(export_guard_dependency)])
def apply_import(
    kind: str,
    file: UploadFile = File(...),
    expected_sha256: str = Form(..., min_length=64, max_length=64),
    source_label: str = Form("", max_length=160),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CONTACTS_ROLES)),
):
    """Needs the `file_sha256` the preview returned: the file that was reviewed is the file that is written."""
    data = _read_upload(file)
    try:
        return service.apply(db, data, file.filename or "", _kind(kind), current_user, expected_sha256, source_label)
    except FileProblem as e:
        raise _file_error(e)
    except service.ApplyRefused as e:
        raise HTTPException(status_code=409, detail={"code": e.code, "message": e.message})


@router.get("/import/runs")
def list_runs(
    kind: str = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CONTACTS_ROLES)),
):
    q = db.query(CatalogImportRun).filter(CatalogImportRun.kind.in_(service.KINDS))
    if kind:
        q = q.filter(CatalogImportRun.kind == _kind(kind))
    return [_run_dict(r) for r in q.order_by(CatalogImportRun.id.desc()).limit(limit).all()]


def _run_dict(run: CatalogImportRun) -> dict:
    return {"id": run.id, "kind": run.kind, "filename": run.filename, "file_sha256": run.file_sha256,
            "rows_total": run.rows_total, "created": run.created_count, "skipped": run.skipped_count,
            "existing": run.unchanged_count, "source_label": run.source_label, "username": run.username,
            "created_at": run.created_at.isoformat() if run.created_at else None}


@router.post("/import/runs/{run_id}/undo", dependencies=[Depends(export_guard_dependency)])
def undo_import_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Delete the rows this run created, unless something now references them (those are listed, not touched)."""
    try:
        return service.undo_run(db, run_id, current_user)
    except service.ApplyRefused as e:
        raise HTTPException(status_code=404 if e.code == "unknown_run" else 409, detail={"code": e.code, "message": e.message})
