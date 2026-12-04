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


def _backup_file_or_404(filename: str) -> Path:
    """A client-supplied file name resolved inside the backup folder, or a plain 404 (never a path error)."""
    try:
        path = resolve_backup_path(BACKUP_DIR, filename)
    except ValueError:
        raise ApiError(404, "backup_not_found", "Backup file not found.")
    if not path.is_file():
        raise ApiError(404, "backup_not_found", "Backup file not found.")
    return path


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


def restore_snapshot_file(db: Session, safe_name: str) -> Path:
    """Deep-check a BACKUP_DIR file and replace the live database with it; returns the
    pre-restore safety copy. Shared by the admin restore and the first-run restore
    (no account exists yet there), so both paths validate and fail the same way."""
    source = _backup_file_or_404(safe_name)
    kind = backup_kind(source.name)
    if kind is None:
        raise ApiError(404, "backup_not_found", "Backup file not found.")

    # Deep-check the file before overwriting the live database (header, integrity, core tables)
    try:
        inspect_backup(source)
    except ValueError as exc:
        raise ApiError(400, "backup_invalid", str(exc))

    live_path = live_sqlite_path()
    plain_source, is_temp = materialize_backup(source)  # already validated above, cannot raise
    try:
        if kind == DUMP_SUFFIX:
            return _restore_postgres(db, plain_source, live_path)
        return _restore_sqlite(db, plain_source, live_path)
    finally:
        if is_temp:
            try:
                plain_source.unlink()
            except OSError:
                pass


def upgrade_restored_schema() -> tuple[bool, str]:
    """Bring a freshly restored snapshot up to the schema the running code expects.

    A backup taken by an older build lacks columns the models read. Until it is upgraded the app answers
    500 to every request, login included, so the pharmacy cannot get back in after its own restore. Runs the
    same safe upgrade the CLI does (it writes a pre-upgrade backup first) and reports what happened.
    Returns (upgraded, note). The note is a code the screen understands, never the exception or the migration
    output: those name paths, SQL and row values, and the answer goes to a browser."""
    if not _schema_behind():
        return False, ""
    from app.modules.platform import safe_upgrade

    lines: list[str] = []
    try:
        code = safe_upgrade.run(out=lines.append)
    except Exception:  # noqa: BLE001 - the database is already swapped; the caller must still answer
        logger.exception("restore: the schema upgrade raised; the restored copy is left as it was")
        return False, "upgrade_failed"
    if code != 0 or _schema_behind():
        logger.error("restore: the schema upgrade did not finish: %s", " | ".join(ln for ln in lines[-4:] if ln))
        return False, "upgrade_failed"
    return True, "upgraded"


def _schema_behind() -> bool:
    from app.core.schema_guard import schema_is_behind
    try:
        return schema_is_behind(engine)
    except Exception:
        return False


def _safety_stamp() -> str:
    return clock.now().strftime("%Y%m%d_%H%M%S_%f")


def _restore_postgres(db: Session, plain_source: Path, live_path) -> Path:
    """Replace a PostgreSQL database from a dump; returns the encrypted pre-restore safety copy."""
    if live_path is not None:
        raise ApiError(400, "backup_engine_mismatch", "This is a PostgreSQL backup; the server is running on SQLite.")
    if not pg_tools_available():
        raise ApiError(400, "pg_restore_missing", "pg_restore is not installed on this server.")
    with WRITE_LOCK:
        safety_path = BACKUP_DIR / f"pre_restore_safety_{_safety_stamp()}{DUMP_SUFFIX}"
        db.close()
        engine.dispose()
        saved = None
        try:
            pg_dump_to(safety_path)
            safety_path = encrypt_backup(safety_path)
            saved = safety_path.name
            pg_restore_from(plain_source)
        except RuntimeError as exc:
            # A restore that stops half way leaves the database in an unknown state: tell the owner where the way back is.
            note = f" The database as it was before this restore is saved as {saved}." if saved else " Nothing was changed."
            raise ApiError(500, "backup_failed", str(exc) + note)
    return safety_path


def _restore_sqlite(db: Session, plain_source: Path, live_path) -> Path:
    """Replace the SQLite file from a snapshot; returns the pre-restore safety copy."""
    if live_path is None:
        raise ApiError(400, "backup_engine_mismatch", "This is a SQLite backup; the server is running on PostgreSQL.")
    with WRITE_LOCK:
        safety_path = BACKUP_DIR / f"pre_restore_safety_{_safety_stamp()}.db"
        if live_path.exists():
            consistent_backup(live_path, safety_path)
            safety_path = encrypt_backup(safety_path)
        db.close()
        engine.dispose()
        # Use SQLite online backup API to restore cleanly and remove stale WAL/SHM sidecars
        for sidecar in (Path(f"{live_path}-wal"), Path(f"{live_path}-shm")):
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass
        consistent_backup(plain_source, live_path)
    return safety_path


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
