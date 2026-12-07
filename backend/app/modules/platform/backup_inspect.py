"""Deep check of a snapshot without touching the live database: SQLite header and counts, pg_dump table of contents."""


from app.modules.platform.backups_pg import (  # noqa: F401  (moved out; these names stay importable here)
    _pg_conn,
    pg_tools_available,
    _run_pg,
    _run_pg_restore,
    pg_dump_to,
    pg_restore_from,
    DUMP_SUFFIX
)
from app.modules.platform.backup_crypto import (  # noqa: F401  (moved out; these names stay importable here)
    _KEY_SALT,
    ENC_SUFFIX,
    _encryption_key,
    encrypt_backup,
    _write_private,
    materialize_backup
)
"""Database backup helpers, shared by the security router and the scheduled-backup task.

SQLite: the file is copied with the native SQLite Online Backup API, which is consistent
even while the pharmacy is working (WAL-safe).
PostgreSQL: snapshots are pg_dump custom-format files (.dump) and restores use pg_restore
with --clean --if-exists, both against the live DATABASE_URL. pg_dump/pg_restore must be
installed on the server (the Dockerfile already installs them).

Scheduled backup is driven by three settings (editable from PUT /api/settings):
  backup_auto_enabled    "true"/"false" (default "false")
  backup_interval_hours  minimum hours between automatic backups (default 24)
  backup_keep_last       how many automatic+manual snapshots to keep (default 14)
Pre-restore safety copies are never pruned.
"""
import logging
import sqlite3
import subprocess
from pathlib import Path



logger = logging.getLogger(__name__)


def inspect_backup(path: Path) -> dict:
    """Deep-check a snapshot without touching the live database. SQLite: header, PRAGMA
    integrity_check, core tables, row counts. PostgreSQL custom dump: pg_restore --list
    table of contents. Encrypted (.enc) files are decrypted with PHARMACORE_BACKUP_KEY first.
    Raises ValueError when the file cannot serve as a restore source."""
    real, is_temp = materialize_backup(path)
    try:
        return _inspect_plain_backup(real)
    finally:
        if is_temp:
            try:
                real.unlink()
            except OSError:
                pass
def _inspect_plain_backup(path: Path) -> dict:
    if path.suffix == DUMP_SUFFIX:
        try:
            proc = subprocess.run(["pg_restore", "--list", str(path)], capture_output=True, text=True, timeout=120)
        except FileNotFoundError:
            raise ValueError("pg_restore is not installed on this server; cannot inspect PostgreSQL backups.")
        if proc.returncode != 0:
            raise ValueError("Backup file is corrupted or not a valid pg_dump archive.")
        tables = sorted({ln.split()[5] for ln in proc.stdout.splitlines()
                         if len(ln.split()) > 5 and ln.split()[3] == "TABLE"})
        if "users" not in tables or "medicines" not in tables:
            raise ValueError("Backup file is incomplete (missing core pharmacy tables).")
        return {"integrity": "ok", "tables": tables, "counts": {}}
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
        counts = {t: conn.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0] for t in tables}
    finally:
        conn.close()
    return {"integrity": "ok", "tables": tables, "counts": counts}
