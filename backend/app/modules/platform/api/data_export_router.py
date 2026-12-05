from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.core.security import require_roles
from app.models import User
from app.modules.platform.data_export import export_full_zip

router = APIRouter()


@router.get("/api/admin/export/full")
def export_full(request: Request, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"])),
                 _guard: None = Depends(export_guard_dependency)):
    """Owner-only zip of every table as CSV plus a manifest. Secrets (password and PIN hashes) are blanked."""
    path, name = export_full_zip(db, current_user, request)
    return FileResponse(path, media_type="application/zip", filename=name, background=BackgroundTask(path.unlink, missing_ok=True))
