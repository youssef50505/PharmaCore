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
import base64
import logging
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.core import database as _db
from app.core.database import IS_SQLITE, SessionLocal, engine
from app.modules.platform.pg_restore_errors import restore_errors, restore_failure
from app.core.security import log_audit
from app.core import clock

logger = logging.getLogger(__name__)

BACKUP_PREFIX = "pharmacore_backup_"
SAFETY_PREFIX = "pre_restore_safety_"
DUMP_SUFFIX = ".dump"
ENC_SUFFIX = ".enc"
BACKUP_SUFFIXES = (".db", DUMP_SUFFIX)

# Optional encryption at rest: set PHARMACORE_BACKUP_KEY to a passphrase (or a ready-made
# Fernet key) and every new snapshot is stored encrypted; restore, dry-run and download
# decrypt on the fly with the same variable. Without it nothing changes.
_KEY_SALT = b"pharmacore-backup-v1"


def _encryption_key() -> Optional[bytes]:
    raw = os.environ.get("PHARMACORE_BACKUP_KEY", "").strip()
    if not raw:
        return None
    from cryptography.fernet import Fernet
    try:
        Fernet(raw.encode())  # a ready-made Fernet key
        return raw.encode()
    except Exception:
        pass
    dk = hashlib.pbkdf2_hmac("sha256", raw.encode(), _KEY_SALT, 200_000, dklen=32)
    return base64.urlsafe_b64encode(dk)


_BACKUP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}\Z")


def resolve_backup_path(base, name: str) -> Path:
    """The one place a client-supplied backup filename becomes a path.

    The name must be a plain file name (letters, digits, dot, dash, underscore; no separators, no leading dot or dash)
    ending in a known backup suffix, and the resolved path (symlinks followed) must still sit inside the backup
    folder. Raises ValueError for anything else, so a caller answers 404 and never touches the filesystem."""
    if not isinstance(name, str) or not _BACKUP_NAME.match(name) or backup_kind(name) is None:
        raise ValueError("invalid backup name")
    root = os.path.realpath(str(base))
    full = os.path.realpath(os.path.join(root, name))
    if not full.startswith(root + os.sep):
        raise ValueError("backup path escapes the backup folder")
    return Path(full)


def backup_kind(name: str) -> Optional[str]:
    """The snapshot format from a backup filename, seeing through the .enc wrapper."""
    if name.startswith("."):
        return None  # working copies (.decrypting_*) are never backups
    inner = name[:-len(ENC_SUFFIX)] if name.endswith(ENC_SUFFIX) else name
    for suf in BACKUP_SUFFIXES:
        if inner.endswith(suf):
            return suf
    return None


def encrypt_backup(path: Path) -> Path:
    """Encrypt a snapshot in place, returning the .enc path. No-op without a key."""
    key = _encryption_key()
    if key is None:
        return path
    from cryptography.fernet import Fernet
    dest = path.with_name(path.name + ENC_SUFFIX)
    tmp = dest.with_name(dest.name + ".partial")
    try:
        _write_private(tmp, Fernet(key).encrypt(path.read_bytes()))
        os.replace(tmp, dest)  # the .enc either exists complete or not at all
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    path.unlink()  # only after the encrypted copy is safely in place
    return dest


def _write_private(path: Path, data: bytes) -> None:
    """Write data to path readable by the server user only, and flush it to disk."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def cleanup_stale_temp_files(max_age_seconds: int = 3600) -> list[str]:
    """Remove leftover working files (.decrypting_*, *.partial) from a crash. A decrypted copy
    left behind would defeat encryption at rest. Recent files are kept: they may be in use."""
    removed = []
    cutoff = time.time() - max_age_seconds
    d = _backup_dir()
    if not d.exists():
        return removed
    for p in list(d.glob(".decrypting_*")) + list(d.glob("*.partial")):
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
                removed.append(p.name)
        except OSError:
            pass
    return removed


def materialize_backup(path: Path) -> tuple[Path, bool]:
    """A readable snapshot path: the file itself, or a decrypted temp copy for .enc files.
    The caller deletes the temp copy when the second element is True. Raises ValueError
    with a clear message when the key is missing or wrong."""
    if not path.name.endswith(ENC_SUFFIX):
        return path, False
    key = _encryption_key()
    if key is None:
        raise ValueError("This backup is encrypted. Set PHARMACORE_BACKUP_KEY to the backup key first.")
    from cryptography.fernet import Fernet, InvalidToken
    inner = path.name[:-len(ENC_SUFFIX)]
    tmp = path.with_name(f".decrypting_{inner}")
    try:
        _write_private(tmp, Fernet(key).decrypt(path.read_bytes()))
    except InvalidToken:
        raise ValueError("This backup cannot be decrypted: the backup key is wrong.")
    return tmp, True


def _pg_conn() -> tuple[str, dict]:
    """(connection URL without the password, environment carrying PGPASSWORD). The password
    goes through the environment because command-line arguments are visible to every process
    on the host."""
    u = engine.url.set(drivername="postgresql")
    env = dict(os.environ)
    if u.password:
        env["PGPASSWORD"] = u.password
    from sqlalchemy.engine import URL
    bare = URL.create(u.drivername, username=u.username, host=u.host, port=u.port, database=u.database, query=u.query)
    return bare.render_as_string(hide_password=False), env


_PG_VERSION_RE = re.compile(r"(\d+(?:\.\d+)?)")


def pg_client_version(tool: str) -> Optional[str]:
    """The version `pg_dump --version` (or `pg_restore --version`) reports, or None when the tool is missing."""
    path = shutil.which(tool)
    if not path:
        return None
    try:
        proc = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    match = _PG_VERSION_RE.search(proc.stdout or "")
    return match.group(1) if match else None


def _pg_major(version: str) -> str:
    return version.split(".")[0]


def pg_tools_mismatch() -> Optional[str]:
    """Why the two PostgreSQL clients cannot be used together, or None when they can.

    The rule follows what actually breaks. The archive format is chosen by the major version - 18.6 and 18.7 both
    write format 1.16 - so two minor releases of the same major read each other's files and only earn a warning.
    Across a major boundary they do not: a dump written by 18.7 fails on a 16 client with "unsupported version (1.16)
    in file header". Both tools were taken from PATH with no comparison at all, so a host that upgraded only pg_dump
    wrote a backup every day and could restore none of them (#2314). The refusal names both versions and which tool
    to bring into line, because "backup failed" sends an operator to look at the disk when the answer is the client.
    """
    dump, restore = pg_client_version("pg_dump"), pg_client_version("pg_restore")
    missing = [name for name, value in (("pg_dump", dump), ("pg_restore", restore)) if value is None]
    if missing:
        return f"{' and '.join(missing)} not found on this server's PATH: PostgreSQL client tools are required."
    if _pg_major(dump) != _pg_major(restore):
        return (f"pg_dump is version {dump} and pg_restore is version {restore}. Their archive formats differ by "
                f"major version, so a backup written by {dump} cannot be read by {restore} and every backup would be "
                f"unreadable. Install pg_restore {_pg_major(dump)}.x (or pg_dump {_pg_major(restore)}.x) so both "
                f"tools share a major version, then restart the server.")
    if dump != restore:
        logger.warning(
            "pg_dump is %s and pg_restore is %s: same major version, so backups stay restorable, but the two tools "
            "come from different minor releases. Install both from the same package when convenient.", dump, restore)
    return None


def pg_tools_available() -> bool:
    return pg_tools_mismatch() is None


def _run_pg(cmd: list[str], timeout: int = 600, env: Optional[dict] = None) -> None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise RuntimeError("pg_dump/pg_restore are not installed on this server.")
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        raise RuntimeError(f"{Path(cmd[0]).name} failed: {tail[0]}")


def _run_pg_restore(cmd: list[str], timeout: int, env: Optional[dict], stdin=None) -> None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, stdin=stdin)
    except FileNotFoundError:
        raise RuntimeError("pg_dump/pg_restore are not installed on this server.")
    for e in restore_errors(proc.stderr or ""):
        logger.warning("pg_restore reported: %s", e)
    failure = restore_failure(proc.returncode, proc.stderr or "")
    if failure:
        raise RuntimeError(failure)


def pg_dump_to(dest: Path) -> None:
    """Consistent snapshot of the live PostgreSQL database (pg_dump custom format).

    Written to a side file and moved into place only when pg_dump succeeded, like the SQLite snapshot: a
    failed or killed dump (server restart, full disk) used to leave a truncated file that listed as the
    newest backup, hid the failure from the scheduler for a whole interval and pushed real backups out
    of the retention window."""
    url, env = _pg_conn()
    dest = Path(dest)
    tmp = dest.with_name(dest.name + ".partial")
    try:
        _run_pg(["pg_dump", "--format=custom", "--file", str(tmp), url], env=env)
        try:
            os.chmod(tmp, 0o600)  # a dump holds every record: server user only
        except OSError:
            pass
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def pg_restore_from(source: Path) -> None:
    """Replace the live PostgreSQL database with a snapshot. Drops existing objects first.

    The archive (pg_dump custom format) is piped to pg_restore's standard input instead of being
    named on the command line, so a snapshot path is never a command-line argument at all and
    neither option injection nor argument-list taint is possible."""
    url, env = _pg_conn()
    with open(source, "rb") as fh:
        _run_pg_restore(["pg_restore", "--clean", "--if-exists", "--no-owner", "--no-privileges",
                         "--dbname", url], timeout=900, env=env, stdin=fh)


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
    """100% consistent, WAL-safe SQLite snapshot using the native SQLite Online Backup API.

    Written to a side file and moved into place with os.replace, so dst_path is either the old
    file or the complete new one, never half written (a crash or a full disk mid-copy used to
    leave a truncated snapshot that listed as a valid backup, or a half-restored live database).
    """
    dst_path = Path(dst_path)
    tmp = dst_path.with_name(dst_path.name + ".partial")
    src_conn = sqlite3.connect(str(src_path), timeout=30)
    try:
        dst_conn = sqlite3.connect(str(tmp), timeout=30)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
        try:
            os.chmod(tmp, 0o600)  # a snapshot holds every record: server user only
        except OSError:
            pass
        os.replace(tmp, dst_path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    finally:
        src_conn.close()


def _mirror_to_second_destination(dest: Path) -> Optional[str]:
    """Copy the new snapshot to the owner's second destination (backup_second_dir setting).

    Never raises: a second copy that cannot be written must not fail the local backup.
    Returns a short status string for the log/audit line, or None when the setting is off.
    """
    from app.modules.platform.backup_destinations import mirror_snapshot, second_destination
    from app.shared.services import get_settings_dict

    db = SessionLocal()
    try:
        s = get_settings_dict(db)
    finally:
        db.close()
    target = second_destination(str(s.get("backup_second_dir", "")), BACKUP_PREFIX, _backup_dir())
    if target is None:
        return None
    try:
        keep_last = max(int(s.get("backup_keep_last", "14") or 14), 1)
    except ValueError:
        keep_last = 14
    return mirror_snapshot(dest, target, keep_last)


def create_backup_file() -> Path:
    """Snapshot the live database into BACKUP_DIR and return the new file's path.

    Also mirrors the snapshot to the optional second destination (backup_second_dir)."""
    ts = clock.now().strftime("%Y%m%d_%H%M%S_%f")
    if IS_SQLITE:
        src = live_sqlite_path()
        if src is None or not src.exists():
            raise FileNotFoundError("SQLite database file not found.")
        dest = _backup_dir() / f"{BACKUP_PREFIX}{ts}.db"
        consistent_backup(src, dest)
        dest = encrypt_backup(dest)
        logger.info("Backup created: %s (SQLite, %s bytes)", dest.name, dest.stat().st_size)
    else:
        mismatch = pg_tools_mismatch()
        if mismatch:
            raise RuntimeError(mismatch)
        dest = _backup_dir() / f"{BACKUP_PREFIX}{ts}{DUMP_SUFFIX}"
        pg_dump_to(dest)
        dest = encrypt_backup(dest)
        _write_backup_metadata(dest)
        _verify_written_backup(dest)
        logger.info("Backup created: %s (PostgreSQL, %s bytes)", dest.name, dest.stat().st_size)
    mirror_status = _mirror_to_second_destination(dest)
    if mirror_status:
        logger.info("Backup second destination: %s", mirror_status)
    return dest


def _metadata_path(dest: Path) -> Path:
    return dest.with_name(dest.name + ".meta.json")


def _write_backup_metadata(dest: Path) -> None:
    """Record which client wrote this snapshot, beside it.

    The archive header carries a format number, not the client version, so the file that can answer "made with 18.7,
    read by 16.16" is this one. A missing sidecar is not an error: older snapshots predate it."""
    try:
        _metadata_path(dest).write_text(json.dumps({
            "pg_client": pg_client_version("pg_dump"),
            "pg_restore": pg_client_version("pg_restore"),
            "created_at": clock.now().isoformat(),
            "bytes": dest.stat().st_size,
        }), encoding="utf-8")
    except OSError as exc:  # a backup is not refused because its note could not be written
        logger.warning("Could not write backup metadata for %s: %s", dest.name, exc)


def backup_metadata(path: Path) -> dict:
    """What is known about the snapshot beside it, or an empty dict for one taken before this existed."""
    try:
        return json.loads(_metadata_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _verify_written_backup(dest: Path) -> None:
    """Read the file back before calling it a backup: a snapshot nobody can restore is worse than none.

    `create_backup` used to answer 200 as soon as the file existed, and the read-back only happened on download or a
    dry run - so a mismatched client left 357 KB on disk, listed as an ordinary backup, that failed with
    "unsupported version" months later (#2314). The file is deleted here, so the folder never holds one."""
    try:
        inspect_backup(dest)
    except ValueError as exc:
        try:
            dest.unlink()
        except OSError:
            pass
        try:
            _metadata_path(dest).unlink()
        except OSError:
            pass
        raise RuntimeError(f"The snapshot was written but cannot be read back, so it was deleted: {exc}")


def list_backup_files() -> list[Path]:
    """Every snapshot in BACKUP_DIR, newest first, including pre-restore safety copies
    (they are real recovery points the owner may need to download)."""
    files = [p for suf in BACKUP_SUFFIXES + (ENC_SUFFIX,) for p in _backup_dir().glob(f"*{suf}")]
    files = [p for p in files if not p.name.startswith(".")]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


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


def _unreadable_archive_message(path: Path, stderr: str) -> str:
    """Why this archive cannot be read here, in the owner's terms.

    "Backup file is corrupted" sends a pharmacy looking for a bad disk. When the file was written by another client
    version the file is perfectly good and the server is the thing to fix, so the message says which client wrote it
    and which one is reading it (#2314)."""
    local = pg_client_version("pg_restore") or "unknown"
    made_with = (backup_metadata(path) or {}).get("pg_client")
    header = ""
    match = re.search(r"unsupported version \(([^)]+)\)", stderr or "")
    if match:
        header = f" (archive format {match.group(1)})"
    if made_with and made_with != local:
        return (f"This backup was written by PostgreSQL client {made_with} and this server reads it with {local}"
                f"{header}. The file is not damaged: the two client versions must match to restore it. Install the "
                f"matching client tools, or take a new backup with this server's client.")
    if header:
        return (f"This backup's archive format{header} is newer than this server's pg_restore {local} can read. "
                f"Install matching PostgreSQL client tools, or take a new backup with this server's client.")
    detail = " ".join((stderr or "").split())
    if detail:
        return f"Backup file is corrupted or not a valid pg_dump archive (pg_restore said: {detail})"
    return "Backup file is corrupted or not a valid pg_dump archive."


def _inspect_plain_backup(path: Path) -> dict:
    if path.suffix == DUMP_SUFFIX:
        try:
            proc = subprocess.run(["pg_restore", "--list", str(path)], capture_output=True, text=True, timeout=120)
        except FileNotFoundError:
            raise ValueError("pg_restore is not installed on this server; cannot inspect PostgreSQL backups.")
        if proc.returncode != 0:
            raise ValueError(_unreadable_archive_message(path, proc.stderr or ""))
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
    from app.shared.services import get_settings_dict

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


def _record_scheduled_backup_failure(db: Session, reason: str) -> None:
    """Put the reason on the trail the owner reads, at most once every twelve hours.

    A refused backup returned None, exactly like "nothing was due": the schedule stayed on, the folder stopped
    growing, and no screen or log line said why (#2314)."""
    from datetime import timedelta

    from app.models.system_audit import AuditLog

    logger.error("Scheduled backup refused: %s", reason)
    recent = (
        db.query(AuditLog)
        .filter(AuditLog.action == "SCHEDULED_BACKUP_FAILED", AuditLog.created_at >= clock.now() - timedelta(hours=12))
        .first()
    )
    if recent:
        return
    log_audit(db, "SCHEDULED_BACKUP_FAILED", "system", "backup_tools", reason[:2000], username="system",
              severity="critical")
    db.commit()


def run_scheduled_backup_if_due(now: Optional[float] = None) -> Optional[str]:
    """Create a scheduled backup when enabled and the newest snapshot is older than the interval.

    Returns the new filename, or None when nothing was due. Safe to call often; the
    scheduler calls it periodically and tests call it directly.
    """
    now = time.time() if now is None else now
    db = SessionLocal()
    try:
        enabled, interval_hours, keep_last = _scheduled_settings(db)
        if not enabled:
            return None
        if not IS_SQLITE:
            blocked = pg_tools_mismatch()
            if blocked:  # an enabled schedule that cannot run must say so, not look like "nothing was due"
                _record_scheduled_backup_failure(db, blocked)
                return None
        existing = [p for p in list_backup_files() if p.name.startswith(BACKUP_PREFIX)]
        # A snapshot whose mtime is in the future was written while the server clock was ahead (a wrong date
        # during setup, later corrected). Counting it as "newest" made the age negative, so the schedule
        # skipped every run until the clock caught up - weeks without a backup. Such a file is ignored here.
        usable = [p for p in existing if p.stat().st_mtime <= now]
        newest = usable[0] if usable else None
        newest_mtime = newest.stat().st_mtime if newest else 0.0
        if now - newest_mtime < interval_hours * 3600:
            age_hours = (now - newest_mtime) / 3600 if newest_mtime else 0.0
            logger.debug(
                "Scheduled backup skipped: newest snapshot is fresh (%.2fh < %.2fh since %s)",
                age_hours,
                interval_hours,
                newest.name if newest else "none",
            )
            return None
        dest = create_backup_file()
        deleted = prune_backups(keep_last)
        details = f"Scheduled backup {dest.name}"
        if deleted:
            details += f"; pruned old snapshots: {', '.join(deleted)}"
        log_audit(db, "SCHEDULED_BACKUP", "system", dest.name, details, username="system")
        db.commit()
        logger.info("Scheduled backup completed: %s (pruned %d old snapshots)", dest.name, len(deleted))
        return dest.name
    finally:
        db.close()
