"""Database backups: create, download, dry run, restore. The work lives in `platform.backup_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Query, Response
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


@router.get("/api/security/restore-incomplete")
def restore_incomplete(current_user: User = Depends(require_roles(["admin"]))):
    """The restore this server started and never finished, or null.

    A restore interrupted by a power cut leaves the database half swapped and nobody to read the answer that was
    on its way back to the browser. The marker is written to the backup folder before the live database is touched,
    so after a restart this endpoint still names the snapshot the owner has to bring back."""
    from app.modules.platform import backups

    return backups.incomplete_restore()


@router.post("/api/security/backup")
def create_backup(
    allow_unrestorable: bool = Query(False, description="Take the backup even though this server cannot restore it "
                                                         "(written to the audit trail)."),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Take a snapshot. Refused with 409 `backup_unrestorable` when this server's pg_restore is older than its
    pg_dump, because that snapshot could not be restored here; the same call with allow_unrestorable=true takes it
    and records the override."""
    return backup_service.create_backup(db, current_user, allow_unrestorable=allow_unrestorable)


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
