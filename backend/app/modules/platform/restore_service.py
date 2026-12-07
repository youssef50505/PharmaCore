"""Database restore: swap the live database for a snapshot, then bring the copy up to this code.

Moved verbatim out of platform/api/backup_api.py so the first-run setup path can use it without a
service importing a router package. backup_api re-exports every name here, so the admin restore,
the tests that call these directly and the first-run restore all reach the same functions.
"""
import logging
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import BACKUP_DIR, WRITE_LOCK, SessionLocal, engine
from app.core.errors import ApiError
from app.modules.platform.backups import (
    DUMP_SUFFIX,
    backup_kind,
    consistent_backup,
    encrypt_backup,
    inspect_backup,
    live_sqlite_path,
    materialize_backup,
    pg_dump_to,
    pg_restore_from,
    pg_tools_available,
    resolve_backup_path,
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

def _eta_state_before_restore(db: Session) -> dict:
    """What ETA already has, read from the live database before the swap.

    ETA's own state is not in this database, so a restore does not roll it back: every receipt ETA accepted after
    the snapshot is still accepted at the tax authority, while the restored copy has its outbox row back at
    `queued` and the worker submits it again. That is a second copy of a receipt that already arrived. The rows
    and the POS chain are captured here and put back after the swap.
    """
    state: dict = {"sent": [], "chain": []}
    try:
        state["sent"] = [
            tuple(r) for r in db.execute(text(
                "SELECT uuid, status, submission_uuid, long_id, sale_id, doc_kind FROM eta_outbox "
                "WHERE uuid IS NOT NULL AND uuid <> '' AND status IN ('submitted', 'valid')"
            )).fetchall()
        ]
        state["chain"] = [tuple(r) for r in db.execute(text("SELECT pos_serial, last_uuid FROM eta_pos_chain")).fetchall()]
    except Exception:  # noqa: BLE001 - a database from before ETA existed has neither table
        db.rollback()
        return {"sent": [], "chain": []}
    return state


def _eta_state_after_restore(state: dict) -> None:
    """Put the captured ETA facts back on top of the restored copy, in its own session and best effort.

    Only rows the restored copy has as unsent are touched: a snapshot that already knew the receipt was accepted,
    or one that has it rejected or superseded, keeps what it says. An old snapshot may not have every column, so
    the SET list is built from the columns the restored table actually has.
    """
    if not state.get("sent") and not state.get("chain"):
        return
    fresh = SessionLocal()
    try:
        try:
            columns = {c["name"] for c in inspect(engine).get_columns("eta_outbox")}
        except Exception:  # noqa: BLE001 - no outbox table in this snapshot: nothing to carry forward
            return
        for uuid, status, submission_uuid, long_id, sale_id, doc_kind in state["sent"]:
            sets = ["status = :status", "next_attempt_at = NULL", "last_error = ''"]
            params: dict = {"uuid": uuid, "status": status}
            if "submission_uuid" in columns:
                sets.append("submission_uuid = :submission_uuid")
                params["submission_uuid"] = submission_uuid or ""
            if "long_id" in columns:
                sets.append("long_id = :long_id")
                params["long_id"] = long_id or ""
            fresh.execute(text(
                f"UPDATE eta_outbox SET {', '.join(sets)} WHERE uuid = :uuid AND status IN ('queued', 'blocked')"
            ), params)
            if sale_id and doc_kind == "sale":
                sale_status = {"submitted": "submitted", "valid": "valid"}.get(status)
                if sale_status:
                    fresh.execute(text(
                        "UPDATE sales SET eta_status = :st, eta_uuid = :uuid WHERE id = :id AND eta_status <> :st"
                    ), {"st": sale_status, "uuid": uuid, "id": sale_id})
        if state["chain"]:
            try:
                fresh.execute(text("UPDATE eta_pos_chain SET last_uuid = :last WHERE pos_serial = :pos"),
                              [{"last": last, "pos": pos} for pos, last in state["chain"]])
            except Exception:  # noqa: BLE001 - chain table missing in a very old snapshot
                pass
        fresh.commit()
        logger.warning("restore: kept %s receipt(s) ETA already accepted from being sent again", len(state["sent"]))
    except Exception:  # noqa: BLE001 - the database is already swapped; a restore must still answer
        fresh.rollback()
        logger.exception("restore: could not carry the ETA outbox forward; the restored copy may resend receipts")
    finally:
        fresh.close()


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
    eta_state = _eta_state_before_restore(db)
    plain_source, is_temp = materialize_backup(source)  # already validated above, cannot raise
    try:
        if kind == DUMP_SUFFIX:
            safety = _restore_postgres(db, plain_source, live_path)
        else:
            safety = _restore_sqlite(db, plain_source, live_path)
        _eta_state_after_restore(eta_state)
        return safety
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
