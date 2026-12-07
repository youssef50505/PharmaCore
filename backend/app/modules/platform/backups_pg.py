"""PostgreSQL side of the backups: pg_dump, pg_restore and the connection they use."""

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
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional


from app.core.database import engine
from app.modules.platform.pg_restore_errors import restore_errors, restore_failure

logger = logging.getLogger(__name__)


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
def pg_tools_available() -> bool:
    return shutil.which("pg_dump") is not None and shutil.which("pg_restore") is not None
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
DUMP_SUFFIX = ".dump"
