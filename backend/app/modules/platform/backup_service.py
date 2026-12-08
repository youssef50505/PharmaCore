"""Backups behind the routes: list, create, download, dry run and restore.

The routes in `api/backup_api.py` keep the guards, the models and the docstrings the API schema carries; everything
that reads a backup file, writes one, or touches the database on the way is here.
"""
import logging
from pathlib import Path

from sqlalchemy.orm import Session

from app.core import clock
import app.core.database as _dbm
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import User
from app.modules.platform.backups import (
    create_backup_file,
    inspect_backup,
    list_backup_files,
    materialize_backup,
)
from app.modules.platform.restore_service import (
    _backup_file_or_404,
    _schema_behind,
    restore_snapshot_file,
    upgrade_restored_schema,
)


def list_backups() -> list[dict]:
    """Every snapshot in the backup folder, newest first."""
    return [
        {
            "filename": f.name,
            "size_kb": round(f.stat().st_size / 1024, 1),
            "created_at": clock.from_timestamp(f.stat().st_mtime).isoformat(),
        }
        for f in list_backup_files()
    ]


def create_backup(db: Session, user: User) -> dict:
    """Take a consistent snapshot, leave an audit line and answer with the file's name and size."""
    with WRITE_LOCK:
        try:
            dest = create_backup_file()
        except FileNotFoundError:
            raise ApiError(404, "backup_source_missing", "SQLite database file not found.")
        except RuntimeError as exc:
            logging.getLogger("pharmacore").warning("backup failed: %s", exc, exc_info=True)
            raise ApiError(500, "backup_failed",
                           "The backup could not be created. Nothing changed; try again, and check the server log if it keeps failing.")
        detail = f"Created consistent backup {dest.name}"
        if dest.name.endswith(".enc"):
            detail += " (encrypted at rest)"
        log_audit(db, "DATABASE_BACKUP", "system", dest.name, detail, user=user)
        db.commit()
        return {"filename": dest.name, "size_kb": round(dest.stat().st_size / 1024, 1)}


def download_backup(filename: str, db: Session, user: User) -> tuple[bytes, str]:
    """Read a snapshot for download (decrypting into a temporary copy when it is encrypted) and audit the download."""
    target = _backup_file_or_404(filename)
    safe_name = target.name
    try:
        real, is_temp = materialize_backup(target)
    except ValueError as exc:
        # the message is ours (app/modules/platform/backups.py), written for the owner: it stays, and the catalog
        # translates it. Only exception text nobody wrote for a user is replaced.
        raise ApiError(400, "backup_invalid", str(exc))
    try:
        content = real.read_bytes()
    finally:
        if is_temp:
            real.unlink()
    # the copy that leaves is the whole database, readable without the key: it is on the trail like the diagnostics bundle
    log_audit(db, "BACKUP_DOWNLOADED", "system", safe_name,
              f"{user.username} downloaded backup {safe_name} (whole database, readable copy)",
              user=user, severity="warning")
    db.commit()
    return content, (safe_name[:-4] if safe_name.endswith(".enc") else safe_name)


def restore_dry_run(filename: str, db: Session, user: User) -> dict:
    """Inspect a snapshot the way a restore would, without touching the live database."""
    source = _backup_file_or_404(filename)
    safe_name = source.name
    try:
        report = inspect_backup(source)
    except ValueError as exc:
        log_audit(db, "BACKUP_DRY_RUN_FAILED", "system", safe_name, str(exc), user=user, severity="warning")
        db.commit()
        raise ApiError(400, "backup_invalid", str(exc))
    log_audit(db, "BACKUP_DRY_RUN", "system", safe_name,
              f"{user.username} verified {safe_name}: {len(report['tables'])} tables, {report['counts'].get('users', 0)} users",
              user=user)
    db.commit()
    return {"filename": safe_name, **report}


def restore_backup(filename: str, confirm: str | None, db: Session, user: User) -> dict:
    """Replace the live database with the snapshot the client named, then bring the copy up to this code."""
    source = _backup_file_or_404(filename)
    safe_name = source.name
    if confirm != safe_name:
        raise ApiError(
            409, "confirmation_required",
            f"confirmation_required: restoring replaces the whole database. Send {{\"confirm\": \"{safe_name}\"}} to proceed.",
        )
    safety_path = restore_snapshot_file(db, safe_name)
    _record_restore(safe_name, safety_path, user)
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


def _record_restore(safe_name: str, safety_path: Path, user: User) -> None:
    """End every earlier session and write the audit entry into the restored database."""
    fresh = _dbm.SessionLocal()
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
            f"{user.username} restored backup {safe_name}; previous database kept as {safety_path.name}; {ended}",
            username=user.username,
            severity="critical",
        )
        fresh.commit()
    finally:
        fresh.close()
