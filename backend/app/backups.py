"""Database backup helpers, shared by the security router and the scheduled-backup task.

SQLite only: the file is copied with the native SQLite Online Backup API, which is
consistent even while the pharmacy is working (WAL-safe). On PostgreSQL these helpers
step aside; the docs recommend the hosting provider's own scheduled backups there.

Scheduled backup is driven by three settings (editable from PUT /api/settings):
  backup_auto_enabled    "true"/"false" (default "false")
  backup_interval_hours  minimum hours between automatic backups (default 24)
  backup_keep_last       how many automatic+manual snapshots to keep (default 14)
Pre-restore safety copies are never pruned.
"""
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from . import database as _db
from .database import IS_SQLITE, SessionLocal, engine
from .security import log_audit

BACKUP_PREFIX = "pharmacore_backup_"
SAFETY_PREFIX = "pre_restore_safety_"


def _backup_dir() -> Path:
    """Read BACKUP_DIR from the database module at call time, so tests that redirect
    it (never touching production backups) keep working."""
    return _db.BACKUP_DIR

_TRUE = {"1", "true", "yes", "on"}


def live_sqlite_path() -> Optional[Path]:
    """The SQLite file the app is actually using (from DATABASE_URL), or None on PostgreSQL."""
    if not IS_SQLITE:
        return None
    return Path(engine.url.database)


def consistent_backup(src_path: Path, dst_path: Path) -> None:
    """100% consistent, WAL-safe SQLite snapshot using the native SQLite Online Backup API."""
    src_conn = sqlite3.connect(str(src_path), timeout=30)
    dst_conn = sqlite3.connect(str(dst_path), timeout=30)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()


def create_backup_file() -> Path:
    """Snapshot the live database into BACKUP_DIR and return the new file's path."""
    src = live_sqlite_path()
    if src is None or not src.exists():
        raise FileNotFoundError("SQLite database file not found.")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest = _backup_dir() / f"{BACKUP_PREFIX}{ts}.db"
    consistent_backup(src, dest)
    return dest


def list_backup_files() -> list[Path]:
    """Every snapshot in BACKUP_DIR, newest first, including pre-restore safety copies
    (they are real recovery points the owner may need to download)."""
    return sorted(_backup_dir().glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)


def inspect_backup(path: Path) -> dict:
    """Deep-check a snapshot without touching the live database: SQLite header, PRAGMA
    integrity_check, core tables, and row counts. Raises ValueError with an Arabic-safe
    message when the file cannot serve as a restore source."""
    with open(path, "rb") as fh:
        header = fh.read(16)
    if header != b"SQLite format 3\x00":
        raise ValueError("Backup file is corrupted or not a valid SQLite database.")
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.DatabaseError:
        raise ValueError("Backup file is corrupted or not a valid SQLite database.")
    try:
        try:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"Backup file failed its integrity check: {exc}")
        if integrity != "ok":
            raise ValueError(f"Backup file failed its integrity check: {integrity}")
        tables = sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"))
        if "users" not in tables or "medicines" not in tables:
            raise ValueError("Backup file is incomplete (missing core pharmacy tables).")
        counts = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
    finally:
        conn.close()
    return {"integrity": "ok", "tables": tables, "counts": counts}


def prune_backups(keep_last: int) -> list[str]:
    """Delete the oldest snapshots beyond keep_last. Returns the deleted filenames."""
    deleted = []
    # Only routine snapshots are pruned; pre-restore safety copies are kept forever.
    snapshots = [p for p in list_backup_files() if p.name.startswith(BACKUP_PREFIX)]
    for p in snapshots[max(keep_last, 0):]:
        try:
            p.unlink()
            deleted.append(p.name)
        except OSError:
            pass
    return deleted


def _scheduled_settings(db: Session) -> tuple[bool, float, int]:
    from .services import get_settings_dict

    s = get_settings_dict(db)
    enabled = str(s.get("backup_auto_enabled", "false")).strip().lower() in _TRUE
    try:
        interval = max(float(s.get("backup_interval_hours", "24") or 24), 0.0)
    except ValueError:
        interval = 24.0
    try:
        keep_last = max(int(s.get("backup_keep_last", "14") or 14), 1)
    except ValueError:
        keep_last = 14
    return enabled, interval, keep_last


def run_scheduled_backup_if_due(now: Optional[float] = None) -> Optional[str]:
    """Create a scheduled backup when enabled and the newest snapshot is older than the interval.

    Returns the new filename, or None when nothing was due. Safe to call often; the
    scheduler calls it periodically and tests call it directly.
    """
    if not IS_SQLITE:
        return None
    now = time.time() if now is None else now
    db = SessionLocal()
    try:
        enabled, interval_hours, keep_last = _scheduled_settings(db)
        if not enabled:
            return None
        existing = [p for p in list_backup_files() if p.name.startswith(BACKUP_PREFIX)]
        newest_mtime = existing[0].stat().st_mtime if existing else 0.0
        if now - newest_mtime < interval_hours * 3600:
            return None
        dest = create_backup_file()
        deleted = prune_backups(keep_last)
        details = f"Scheduled backup {dest.name}"
        if deleted:
            details += f"; pruned old snapshots: {', '.join(deleted)}"
        log_audit(db, "SCHEDULED_BACKUP", "system", dest.name, details, username="system")
        db.commit()
        return dest.name
    finally:
        db.close()
