
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.modules.platform.data_export import build_export_zip
from app.core.database import get_db
from app.models import User
from app.core.guards import export_guard_dependency
from app.core.security import log_audit, require_roles
from app.core import clock

router = APIRouter()


@router.get("/api/admin/export/full")
def export_full(request: Request, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"])),
                 _guard: None = Depends(export_guard_dependency)):
    """Owner-only zip of every table as CSV plus a manifest. Secrets (password and PIN hashes) are blanked."""
    path, manifest = build_export_zip()
    rows = sum(t["rows"] for t in manifest["tables"].values())
    log_audit(db, "DATA_EXPORTED", "system", "", f"Full data export: {len(manifest['tables'])} tables, {rows} rows",
              user=current_user, severity="warning", request=request)
    db.commit()
    name = f"pharmacore_export_{clock.now().strftime('%Y%m%d_%H%M%S')}.zip"
    return FileResponse(path, media_type="application/zip", filename=name, background=BackgroundTask(path.unlink, missing_ok=True))
