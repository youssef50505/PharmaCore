"""Database backups: create, download, dry run, restore. The work lives in `platform.backup_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.platform import backup_service

router = APIRouter()

# The restore work lives in platform/restore_service.py; these names stay importable from here.
from app.modules.platform.restore_service import (  # noqa: E402,F401
    _backup_file_or_404,
    _restore_postgres,
    _restore_sqlite,
    _safety_stamp,
    _schema_behind,
    restore_snapshot_file,
    upgrade_restored_schema,
)


@router.get("/api/security/backups")
def list_backups(current_user: User = Depends(require_roles(["admin"]))):
    return backup_service.list_backups()


@router.post("/api/security/backup")
def create_backup(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return backup_service.create_backup(db, current_user)


@router.get("/api/security/backup/download/{filename}")
def download_backup(
    filename: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    content, download_name = backup_service.download_backup(filename, db, current_user)
    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename={download_name}"},
    )


class RestoreConfirm(BaseModel):
    """Restoring replaces the whole database, so the client must send the exact filename back."""
    confirm: str = ""


@router.post("/api/security/restore/{filename}/dry-run")
def restore_dry_run(
    filename: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Inspect a snapshot the way a restore would, without touching the live database."""
    return backup_service.restore_dry_run(filename, db, current_user)


@router.post("/api/security/restore/{filename}")
def restore_backup(
    filename: str,
    payload: Optional[RestoreConfirm] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return backup_service.restore_backup(filename, payload.confirm if payload else None, db, current_user)
