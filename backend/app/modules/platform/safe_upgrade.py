"""Safe database upgrade: back up first, then run the Alembic migrations, and say plainly what happened.

    python -m app.modules.platform.safe_upgrade            # back up, then upgrade to the newest revision
    python -m app.modules.platform.safe_upgrade --check    # only report where the database stands (changes nothing)

Docker:  docker compose run --rm api python -m app.modules.platform.safe_upgrade     (run it before `docker compose up -d` on every update)

Exit code 0: up to date, or upgraded. 1: the backup failed, or a migration stopped. PostgreSQL runs the whole
upgrade in one transaction, so a stop leaves the database untouched. On SQLite each step commits on its own, so a
stop leaves the database at the last step that applied and the message names that revision; every step is guarded,
so fixing the rows it lists and running it again carries on from there. The backup is the way back either way. A database the app created itself and that was never stamped is stamped at the baseline first:
the revisions after the baseline only add things that are checked for, so this is safe on an existing install."""
import logging
import sys
import time
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError

from app.core import database as _dbm
from app.modules.platform.backups import create_backup_file, restorability
from app.modules.platform.system_status import migration_state

logger = logging.getLogger("pharmacore")


def _record_unrestorable_backup(path: Path, verdict: dict) -> None:
    """Put the pre-upgrade snapshot on the trail when this server cannot restore it.

    Same action as the owner's own override in the backups screen, because it is the same fact: a snapshot was
    taken that this machine could not load, and whoever reads the trail later has to see why it was taken anyway."""
    from app.core.security import log_audit

    db = _dbm.SessionLocal()
    try:
        log_audit(
            db, "DATABASE_BACKUP_UNRESTORABLE", "system", Path(path).name,
            f"Pre-upgrade backup {Path(path).name} written by pg_dump {verdict['dump_version']}; this server has "
            f"pg_restore {verdict['restore_version']}, so it cannot be restored here. The upgrade continued: a "
            "pharmacy left on an old build is the worse trade.",
            username="system", severity="warning")
        db.commit()
    except Exception:  # noqa: BLE001 - the upgrade must not stop because the trail could not be written
        logger.warning("could not record the unrestorable pre-upgrade backup", exc_info=True)
    finally:
        db.close()


def _resolve_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[3]


ROOT = _resolve_root()
BASELINE = "0001_baseline"

# How long one migration statement may wait for a writer before it gives up, how many times the whole upgrade is
# tried, and how long to let the shop breathe between tries. Measured on a 285 MB pharmacy (200k invoices, 400k
# lines): the money conversion 0012_money_numeric_rest takes 73s, and a sale landing during it deadlocked the run
# (AccessExclusiveLock on sale_items against the sale's own row lock and foreign-key share lock). The whole upgrade
# is one transaction, so a failed try leaves nothing behind and re-running it is safe.
PG_LOCK_TIMEOUT = "10s"
PG_ATTEMPTS = 3
PG_RETRY_SLEEP = 5
# lock_not_available, deadlock_detected
_LOCK_SQLSTATES = ("55P03", "40P01")


def _is_lock_conflict(exc: BaseException) -> bool:
    """True when the upgrade stopped because a sale or a report held a table it has to change."""
    orig = getattr(exc, "orig", None)
    state = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if state in _LOCK_SQLSTATES:
        return True
    text = str(orig or exc).lower()
    return "lock timeout" in text or "deadlock detected" in text


def _upgrade_postgres(cfg: Config, out=print) -> None:
    """The whole PostgreSQL upgrade in one transaction, without waiting forever for a pharmacy that is selling.

    The migration connection carries a lock_timeout: instead of blocking behind a live sale (and deadlocking with
    it) the run stops, rolls back cleanly and tries again a few times. If the shop never goes quiet the caller
    tells the owner to stop the app for two minutes, which is the honest answer rather than a raw deadlock.
    """
    last: BaseException | None = None
    for attempt in range(1, PG_ATTEMPTS + 1):
        conn = _dbm.engine.connect()
        try:
            conn.exec_driver_sql(f"SET lock_timeout = '{PG_LOCK_TIMEOUT}'")
            # migrations/env.py runs the revision on a connection handed in here and leaves the commit to us
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            conn.commit()
            return
        except OperationalError as exc:
            conn.rollback()
            if not _is_lock_conflict(exc):
                raise
            last = exc
            if attempt < PG_ATTEMPTS:
                out(f"Attempt {attempt} of {PG_ATTEMPTS}: a sale or a report held a table the upgrade changes "
                    f"(lock timeout {PG_LOCK_TIMEOUT}). Trying again in {PG_RETRY_SLEEP}s.")
                time.sleep(PG_RETRY_SLEEP)
        finally:
            cfg.attributes.pop("connection", None)
            conn.close()
    assert last is not None
    raise last


def _cfg() -> Config:
    root = _resolve_root() if (getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")) else ROOT
    c = Config(str(root / "alembic.ini"))
    c.set_main_option("script_location", str(root / "migrations"))
    return c


def _revisions_after(cfg: Config, current: str | None) -> list[str]:
    """Every revision newer than `current`, oldest first."""
    steps = [r.revision for r in reversed(list(ScriptDirectory.from_config(cfg).walk_revisions()))]
    if not current or current not in steps:
        return steps
    return steps[steps.index(current) + 1:]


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
            # allow_unrestorable: an upgrade is not a destructive act, and leaving the pharmacy on an old build
            # because this server's pg_restore is older than its pg_dump is the worse of the two problems. The
            # snapshot is taken, said out loud, and recorded on the trail instead (#2314).
            path = create_backup_file(allow_unrestorable=True)
        except Exception as e:  # no backup, no migration
            out(f"STOP: the backup failed ({e}). Nothing was changed. Fix the backup first, then run this again.")
            return 1
        out(f"Backup written: {path}")
        verdict = restorability(path)
        if verdict["restorable"] is False:
            _record_unrestorable_backup(path, verdict)
            out("WARNING: this backup cannot be restored on this server: it was written by pg_dump "
                f"{verdict['dump_version']} and the pg_restore here is {verdict['restore_version']}. "
                "The upgrade goes ahead. Fix the PostgreSQL client versions on this server, then take a fresh backup.")
            out("تحذير: النسخة دي مش هترجع على السيرفر ده — مكتوبة بـpg_dump "
                f"{verdict['dump_version']} والموجود هنا {verdict['restore_version']}. الترقية هتكمّل. "
                "ظبّط إصدارات عميل PostgreSQL على السيرفر، وبعدها خُد نسخة جديدة.")
    else:
        out("Empty database: no backup needed.")
    cfg = _cfg()
    try:
        if existing and state["state"] == "not_tracked":
            command.stamp(cfg, BASELINE)
            out(f"Existing database was never tracked by Alembic: stamped at {BASELINE}.")
        if _dbm.IS_SQLITE:
            # One revision per command. SQLite commits DDL on its own, so a single run that stops at a later
            # revision leaves the earlier steps on disk while the version row still names the revision it started
            # from: the owner is then told the database is older than it is, and the engine's schema guard reads the
            # same stale number. Stepping one at a time keeps the recorded revision true after every step.
            for revision in _revisions_after(cfg, migration_state()["current"]):
                command.upgrade(cfg, revision)
        else:
            _upgrade_postgres(cfg, out)  # PostgreSQL: the whole upgrade in one transaction
    except Exception as e:
        after = migration_state()
        # The revision is read again after the stop, not reused from before it: the steps that ran before the
        # failing one are on disk (SQLite commits each step on its own), so reporting the starting revision would
        # tell an owner their database is older than it is and send them to a backup they do not need.
        stopped_at = after["current"] or "not tracked"
        out(f"STOP: the upgrade did not finish. Nothing was deleted. Database revision is now: {stopped_at}.")
        if _is_lock_conflict(e):
            out("الترقية محتاجة التطبيق يقف دقيقتين: فيه بيع أو تقرير ماسك الجدول اللي الترقية بتغيّره. "
                "اقفل التطبيق (docker compose stop api)، شغّل الترقية، وبعدها docker compose up -d.")
            out("The upgrade needs the app stopped for about two minutes: a sale or a report kept holding the "
                "tables it changes. Stop the API, run this again, then start it. The backup above is the way back.")
        out("توقفت ترقية قاعدة البيانات ولم يُحذف أي شيء. أصلح الصف أو الإعداد المذكور بالأعلى، ثم شغّل الترقية مرة أخرى.")
        out(str(e))
        if existing:
            out(f"The backup above is the way back. Fix the rows or settings named above, then run this again: "
                f"the steps already applied are skipped or guarded, so re-running it is safe.")
        return 1
    after = migration_state()
    out(f"Done. Database revision: {after['current']}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    return run(check_only="--check" in args)


if __name__ == "__main__":
    sys.exit(main())
