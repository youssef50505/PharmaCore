"""Database backups: create, download, dry run, restore."""
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session
from pydantic import BaseModel

from app.core import clock
from app.modules.platform.backups import (
    DUMP_SUFFIX,
    backup_kind,
    consistent_backup,
    create_backup_file,
    encrypt_backup,
    inspect_backup,
    list_backup_files,
    live_sqlite_path,
    materialize_backup,
    pg_dump_to,
    pg_restore_from,
    pg_tools_available,
    resolve_backup_path,
)
from app.core.errors import ApiError
from app.core.database import BACKUP_DIR, SessionLocal, WRITE_LOCK, engine, get_db
from app.models import User
from app.core.security import log_audit, require_roles

logger = logging.getLogger("pharmacore")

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
    return [
        {
            "filename": f.name,
            "size_kb": round(f.stat().st_size / 1024, 1),
            "created_at": clock.from_timestamp(f.stat().st_mtime).isoformat(),
        }
        for f in list_backup_files()
    ]


@router.post("/api/security/backup")
def create_backup(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    with WRITE_LOCK:
        try:
            dest = create_backup_file()
        except FileNotFoundError:
            raise ApiError(404, "backup_source_missing", "SQLite database file not found.")
        except RuntimeError as exc:
            raise ApiError(500, "backup_failed", str(exc))
        detail = f"Created consistent backup {dest.name}"
        if dest.name.endswith(".enc"):
            detail += " (encrypted at rest)"
        log_audit(db, "DATABASE_BACKUP", "system", dest.name, detail, user=current_user)
        db.commit()
        return {"filename": dest.name, "size_kb": round(dest.stat().st_size / 1024, 1)}


@router.get("/api/security/backup/download/{filename}")
def download_backup(
    filename: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    target = _backup_file_or_404(filename)
    safe_name = target.name
    try:
        real, is_temp = materialize_backup(target)
    except ValueError as exc:
        raise ApiError(400, "backup_invalid", str(exc))
    try:
        content = real.read_bytes()
    finally:
        if is_temp:
            real.unlink()
    # the copy that leaves is the whole database, readable without the key: it is on the trail like the diagnostics bundle
    log_audit(db, "BACKUP_DOWNLOADED", "system", safe_name,
              f"{current_user.username} downloaded backup {safe_name} (whole database, readable copy)",
              user=current_user, severity="warning")
    db.commit()
    download_name = safe_name[:-4] if safe_name.endswith(".enc") else safe_name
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
    source = _backup_file_or_404(filename)
    safe_name = source.name
    try:
        report = inspect_backup(source)
    except ValueError as exc:
        log_audit(db, "BACKUP_DRY_RUN_FAILED", "system", safe_name, str(exc), user=current_user, severity="warning")
        db.commit()
        raise ApiError(400, "backup_invalid", str(exc))
    log_audit(db, "BACKUP_DRY_RUN", "system", safe_name,
              f"{current_user.username} verified {safe_name}: {len(report['tables'])} tables, {report['counts'].get('users', 0)} users",
              user=current_user)
    db.commit()
    return {"filename": safe_name, **report}


@router.post("/api/security/restore/{filename}")
def restore_backup(
    filename: str,
    payload: Optional[RestoreConfirm] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    source = _backup_file_or_404(filename)
    safe_name = source.name
    if not payload or payload.confirm != safe_name:
        raise ApiError(
            409, "confirmation_required",
            f"confirmation_required: restoring replaces the whole database. Send {{\"confirm\": \"{safe_name}\"}} to proceed.",
        )
    safety_path = restore_snapshot_file(db, safe_name)
    _record_restore(safe_name, safety_path, current_user)
    # An older backup can predate columns the running code needs. Swapping the file alone left every later
    # request (login included) dying on a missing column, so the restore brings the copy up to the code now.
    upgraded, note = upgrade_restored_schema()
    return {
        "status": "restored",
        "filename": safe_name,
        "safety_backup": safety_path.name,
        "schema_needs_upgrade": _schema_behind(),
        "schema_upgraded": upgraded,
        "schema_note": note,
    }


def _record_restore(safe_name: str, safety_path: Path, current_user: User) -> None:
    """End every earlier session and write the audit entry into the restored database."""
    fresh = SessionLocal()
    try:
        # Tokens signed before the restore may point at accounts the backup changed or removed.
        # Bumping every token_version ends all earlier sessions (the owner signs in again).
        ended = "all earlier sessions ended"
        try:
            fresh.execute(User.__table__.update().values(token_version=User.__table__.c.token_version + 1))
        except Exception:
            fresh.rollback()  # a very old backup without the column: its tokens cannot match anyway
            ended = "sessions could not be ended automatically (old backup schema)"
        log_audit(
            fresh,
            "DATABASE_RESTORED",
            "system",
            safe_name,
            f"{current_user.username} restored backup {safe_name}; previous database kept as {safety_path.name}; {ended}",
            username=current_user.username,
            severity="critical",
        )
        fresh.commit()
    finally:
        fresh.close()
