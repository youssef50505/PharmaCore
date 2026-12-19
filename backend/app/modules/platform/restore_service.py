"""Database restore: swap the live database for a snapshot, then bring the copy up to this code.

Moved verbatim out of platform/api/backup_api.py so the first-run setup path can use it without a
service importing a router package. backup_api re-exports every name here, so the admin restore,
the tests that call these directly and the first-run restore all reach the same functions.
"""
import logging
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
import app.core.database as _dbm
from app.core.database import BACKUP_DIR, WRITE_LOCK
from app.core.errors import ApiError
from app.modules.platform import backups
from app.modules.platform.backups import (
    DUMP_SUFFIX,
    UnrestorableBackup,
    archive_restorability,
    backup_kind,
    consistent_backup,
    encrypt_backup,
    inspect_backup,
    live_sqlite_path,
    materialize_backup,
    pg_dump_to,
    pg_restore_from,
    pg_tools_available,
    recorded_dump_version,
    resolve_backup_path,
    unrestorable_message,
    unrestorable_message_ar,
)

logger = logging.getLogger("pharmacore")


def _backup_file_or_404(filename: str) -> Path:
    """A client-supplied file name resolved inside the backup folder, or a plain 404 (never a path error)."""
    try:
        path = resolve_backup_path(BACKUP_DIR, filename)
    except ValueError:
        raise ApiError(404, "backup_not_found", "Backup file not found.")
    if not path.is_file():
        raise ApiError(404, "backup_not_found", "Backup file not found.")
    return path

def client_too_old(dump_version: Optional[str], restore_version: Optional[str]) -> ApiError:
    """The one refusal for "the file is fine, this server's client is older", in the owner's words (#2314).

    One constructor for all three points - create, inspect and restore - so the same condition cannot answer 400
    "the backup file failed its checks" on one path and 409 on another."""
    return ApiError(409, "backup_client_too_old", unrestorable_message(dump_version, restore_version),
                    detail_ar=unrestorable_message_ar(dump_version, restore_version),
                    extra={"dump_version": dump_version, "restore_version": restore_version})


def version_refusal(source: Path) -> Optional[ApiError]:
    """The refusal a restore and a dry run answer with when this server's pg_restore is older than the snapshot.

    Answered before anything is inspected or swapped, and in the owner's words: pg_restore's own line about an
    unsupported archive version reads like the file is broken, and it is not - the client here is (#2314).
    The installed client is read through `backups` so this is the same value the list, the create and the deep
    check see: read through a per-module import, a machine that has pg_restore installed could be judged by one
    version here and another one there."""
    if backup_kind(source.name) != DUMP_SUFFIX:
        return None
    dump_v, restore_v = recorded_dump_version(source), backups.pg_restore_version()
    ok, _reason = archive_restorability(dump_v, restore_v)
    if ok is not False:
        return None
    return client_too_old(dump_v, restore_v)


def restore_snapshot_file(db: Session, safe_name: str) -> Path:
    """Deep-check a BACKUP_DIR file and replace the live database with it; returns the
    pre-restore safety copy. Shared by the admin restore and the first-run restore
    (no account exists yet there), so both paths validate and fail the same way."""
    source = _backup_file_or_404(safe_name)
    kind = backup_kind(source.name)
    if kind is None:
        raise ApiError(404, "backup_not_found", "Backup file not found.")

    refusal = version_refusal(source)  # before the deep check: a newer archive is not a damaged one
    if refusal is not None:
        raise refusal

    # Deep-check the file before overwriting the live database (header, integrity, core tables)
    try:
        inspect_backup(source)
    except UnrestorableBackup as exc:  # a newer archive the client here cannot read, not a damaged file
        raise client_too_old(exc.dump_version, exc.restore_version)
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
        return schema_is_behind(_dbm.engine)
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
        _dbm.engine.dispose()
        saved = None
        try:
            pg_dump_to(safety_path)
            safety_path = encrypt_backup(safety_path)
            saved = safety_path.name
            # On disk before the live database is touched: a power cut here leaves no answer to read, and the safety
            # copy's name would otherwise exist only in the response that never came.
            backups.mark_restore_started(saved, plain_source.name)
            pg_restore_from(plain_source)
            backups.clear_restore_marker()
        except RuntimeError as exc:
            # A restore that stops half way leaves the database in an unknown state: tell the owner where the way back is.
            note = f" The database as it was before this restore is saved as {saved}." if saved else " Nothing was changed."
            note_ar = f" الداتابيز زي ما كانت قبل الاسترجاع محفوظة في {saved}." if saved else " مفيش حاجة اتغيرت."
            logging.getLogger("pharmacore").warning("restore failed: %s", exc, exc_info=True)
            raise ApiError(500, "backup_failed", "The restore failed." + note,
                           detail_ar="الاسترجاع فشل." + note_ar)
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
            backups.mark_restore_started(safety_path.name, plain_source.name)
        db.close()
        _dbm.engine.dispose()
        # Use SQLite online backup API to restore cleanly and remove stale WAL/SHM sidecars
        for sidecar in (Path(f"{live_path}-wal"), Path(f"{live_path}-shm")):
            if sidecar.exists():
                try:
                    sidecar.unlink()
                except OSError:
                    pass
        consistent_backup(plain_source, live_path)
        backups.clear_restore_marker()
    return safety_path
