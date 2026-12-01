"""Safe database upgrade: back up first, then run the Alembic migrations, and say plainly what happened.

    python -m app.modules.platform.safe_upgrade            # back up, then upgrade to the newest revision
    python -m app.modules.platform.safe_upgrade --check    # only report where the database stands (changes nothing)

Docker:  docker compose run --rm api python -m app.modules.platform.safe_upgrade     (run it before `docker compose up -d` on every update)

Exit code 0: up to date, or upgraded. 1: the backup failed, or a migration stopped. In both cases the
database was not changed by this command (PostgreSQL runs the whole upgrade in one transaction; on SQLite use the
backup it just wrote). A database the app created itself and that was never stamped is stamped at the baseline first:
the revisions after the baseline only add things that are checked for, so this is safe on an existing install."""
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.core import database as _dbm
from app.modules.platform.backups import create_backup_file
from app.modules.platform.system_status import migration_state

def _resolve_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[3]


ROOT = _resolve_root()
BASELINE = "0001_baseline"


def _cfg() -> Config:
    root = _resolve_root() if (getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")) else ROOT
    c = Config(str(root / "alembic.ini"))
    c.set_main_option("script_location", str(root / "migrations"))
    return c


def _has_app_tables() -> bool:
    return "users" in inspect(_dbm.engine).get_table_names()


def run(check_only: bool = False, out=print) -> int:
    state = migration_state()
    existing = _has_app_tables()
    out(f"database: {'existing' if existing else 'empty'}, revision: {state['current'] or 'not tracked'}, newest: {state['head']}")
    if state["state"] == "up_to_date":
        out("Already up to date. Nothing to do.")
        return 0
    if state["state"] == "newer_database":
        # "Can't locate revision" is the wording the desktop shell matches to show its "database is newer" screen
        out(f"STOP: Can't locate revision {state['current']}: this database is newer than this version of the app (newest it knows: {state['head']}). "
            "It was migrated by a newer version. Nothing was changed and no backup was taken. Install the newer version again, or restore a backup taken before that update.")
        return 1
    if check_only:
        what = "will be stamped at the baseline, then upgraded" if state["state"] == "not_tracked" and existing else "will be upgraded"
        out(f"Not up to date: the database {what} to {state['head']}. Run without --check to apply it (a backup is taken first).")
        return 0
    if existing:
        try:
            path = create_backup_file()
        except Exception as e:  # no backup, no migration
            out(f"STOP: the backup failed ({e}). Nothing was changed. Fix the backup first, then run this again.")
            return 1
        out(f"Backup written: {path}")
    else:
        out("Empty database: no backup needed.")
    cfg = _cfg()
    try:
        if existing and state["state"] == "not_tracked":
            command.stamp(cfg, BASELINE)
            out(f"Existing database was never tracked by Alembic: stamped at {BASELINE}.")
        command.upgrade(cfg, "head")
    except Exception as e:
        after = migration_state()
        out(f"STOP: the upgrade did not finish. Nothing was deleted. Database revision is now: {after['current'] or 'not tracked'}.")
        out(str(e))
        if existing:
            out("The backup above is the way back. Fix the rows or settings named above, then run this again.")
        return 1
    after = migration_state()
    out(f"Done. Database revision: {after['current']}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    return run(check_only="--check" in args)


if __name__ == "__main__":
    sys.exit(main())
