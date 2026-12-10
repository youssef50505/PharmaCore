"""Owner-facing health numbers: database size, last backup, server errors, migration state.

Server errors are kept in the audit log (action SERVER_ERROR) so the 24 hour count survives a restart.
"""
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.core import database as _dbm
from app.modules.platform.backups import list_backup_files
from app.core.logging_setup import log_format_name
from app.models import AuditLog
from app.core import clock

logger = logging.getLogger("pharmacore")

SERVER_ERROR_ACTION = "SERVER_ERROR"
# A burst of failures must not fill the audit log: after this many in one hour only the log file grows.
MAX_ERROR_ROWS_PER_HOUR = 200


def record_server_error(method: str, path: str, request_id: str, exc: BaseException) -> None:
    """Best effort. Never raises: it runs inside the error handler."""
    try:
        db = _dbm.SessionLocal()
        try:
            since = clock.now() - timedelta(hours=1)
            recent = db.query(func.count(AuditLog.id)).filter(
                AuditLog.action == SERVER_ERROR_ACTION, AuditLog.created_at >= since).scalar() or 0
            if recent >= MAX_ERROR_ROWS_PER_HOUR:
                return
            db.add(AuditLog(
                username="system", action=SERVER_ERROR_ACTION, entity_type="request", entity_id=request_id or "",
                details=f"{method} {path}: {type(exc).__name__}"[:500], severity="error"))
            db.commit()
        finally:
            db.close()
    except Exception:
        logger.warning("could not record server error in the audit log", exc_info=True)


def _database() -> dict:
    out = {"engine": "sqlite" if _dbm.IS_SQLITE else "postgresql", "size_mb": None}
    try:
        if _dbm.IS_SQLITE:
            p = Path(_dbm.engine.url.database or "")
            if p.is_file():
                # WAL mode keeps recent writes in the -wal file until a checkpoint, so count it too.
                total = p.stat().st_size
                wal = p.with_name(p.name + "-wal")
                if wal.is_file():
                    total += wal.stat().st_size
                out["size_mb"] = round(total / 1048576, 2)
        else:
            with _dbm.engine.connect() as conn:
                size = conn.execute(text("SELECT pg_database_size(current_database())")).scalar()
            out["size_mb"] = round(float(size) / 1048576, 2)
    except Exception:
        logger.warning("could not read the database size", exc_info=True)
    return out


def _last_backup() -> dict:
    from app.modules.platform.backups import pg_restore_version, restorability

    files = list_backup_files()
    if not files:
        return {"filename": None, "created_at": None, "age_hours": None, "count": 0,
                "restorable": None, "dump_version": None, "restore_version": None}
    newest = files[0]
    made = clock.from_timestamp(newest.stat().st_mtime)
    # Whether this machine could actually restore the newest copy: the health panel says it, so a snapshot that
    # looks healthy by age is never trusted by accident (#2314).
    verdict = restorability(newest, pg_restore_version())
    return {
        "filename": newest.name,
        "created_at": made.isoformat(timespec="seconds"),
        "age_hours": round((clock.now() - made).total_seconds() / 3600, 1),
        "count": len(files),
        **verdict,
    }


def _errors(db: Session) -> dict:
    since = clock.now() - timedelta(hours=24)
    base = db.query(func.count(AuditLog.id)).filter(AuditLog.created_at >= since)
    return {
        "server_errors_24h": int(base.filter(AuditLog.action == SERVER_ERROR_ACTION).scalar() or 0),
        "failed_logins_24h": int(base.filter(AuditLog.action == "LOGIN_FAILED").scalar() or 0),
    }


def _migrations_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[3]


def migration_state() -> dict:
    """Compare the revision stored in the database with the newest revision in backend/migrations.

    not_tracked: the database was never stamped (created by the app itself), so nothing can be said to be pending.
    newer_database: its revision is unknown to this version of the app (migrated by a newer one); never upgraded."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = _migrations_root()
    cfg = Config()
    cfg.set_main_option("script_location", str(root / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    current: Optional[str] = None
    try:
        with _dbm.engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
            current = row[0] if row else None
    except Exception:
        current = None
    if current is None:
        return {"state": "not_tracked", "current": None, "head": head, "pending": []}
    if current == head:
        return {"state": "up_to_date", "current": current, "head": head, "pending": []}
    known = True
    try:
        known = script.get_revision(current) is not None
    except Exception:
        known = False
    if not known:
        # the database was migrated by a newer version than this one (an installer rollback or an old copy of the app)
        return {"state": "newer_database", "current": current, "head": head, "pending": []}
    pending = []
    try:
        pending = [r.revision for r in script.iterate_revisions(head, current) if r.revision != current]
    except Exception:
        pending = [head]
    return {"state": "pending", "current": current, "head": head, "pending": pending}


def build_status(db: Session) -> dict:
    return {
        "generated_at": clock.now().isoformat(timespec="seconds"),
        "database": _database(),
        "last_backup": _last_backup(),
        "errors": _errors(db),
        "migrations": migration_state(),
        "log_format": log_format_name(),
    }
