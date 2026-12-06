"""Shared test isolation for running the whole suite in one process.

Every test file sets DATABASE_URL at import time, but the SQLAlchemy engine binds only once
(to whichever file is imported first). Files also redirect module-level paths and keep
in-memory state (login throttle). This file makes a single-process run behave like the
per-file runs CI does:

* the first import binds to a throwaway temporary database, never backend/data/pharmacore.db;
* before every test module, the backup directory (in app.core.database and the admin router) is reset
  to a temp folder, or to the module's own TEST_BACKUP_DIR if it declares one;
* the DB-backed login throttle (login_throttle table) is cleared before every module.
"""
import faulthandler
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

_SESSION_TMP = Path(tempfile.mkdtemp(prefix="pharmacore_suite_"))
_PG_URL = os.environ.get("PHARMACORE_TEST_PG")
if _PG_URL:
    # PostgreSQL mode (opt-in, same convention as tests/test_smoke_postgres.py):
    # the whole suite shares one scratch PG database. Bind the engine NOW,
    # before any test module import — modules overwrite DATABASE_URL with their
    # own sqlite paths at import time, which only matters if the engine is not
    # created yet. Point PHARMACORE_TEST_PG at scratch data only.
    os.environ["DATABASE_URL"] = _PG_URL
else:
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(_SESSION_TMP / 'suite.db').as_posix()}")
# Demo data is off by default (known passwords); the suite logs in with the demo accounts.
os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if _PG_URL:
    import app.core.database as _pg_engine_bind  # noqa: F401,E402

import pytest  # noqa: E402

# --- Frozen business clock ---------------------------------------------------
# PharmaCore keeps pharmacy wall-clock time (Africa/Cairo) in app.core.clock. Suites that mix
# the server clock (date.today()/datetime.now() = UTC on CI runners) with the app clock, stamp
# rows "minutes before midnight", or close "last month" only fail when a run straddles a day or
# month boundary (22:00-24:00 UTC is the next Cairo day). Pin the business clock to a fixed
# midday so results never depend on when CI runs. Real elapsed time still passes, so throttles
# and timeouts keep working; only the calendar is frozen. Test modules import after this file,
# so `from app.core.clock import now` picks up the frozen functions too.
import app.core.clock as _clock_mod  # noqa: E402

_CLOCK_ANCHOR = _clock_mod.now().replace(day=15, hour=12, minute=0, second=0, microsecond=0)
if os.environ.get("PHARMACORE_TEST_ANCHOR"):  # longevity check: PHARMACORE_TEST_ANCHOR=2027-01-15 runs the suite as if in that month
    _a = datetime.fromisoformat(os.environ["PHARMACORE_TEST_ANCHOR"])
    _CLOCK_ANCHOR = _CLOCK_ANCHOR.replace(year=_a.year, month=_a.month, day=_a.day)
# midday on the 15th of the current month: past every fixed fixture date, never near midnight,
# a month boundary, or the first days of a month (seed 'last month' windows)
_CLOCK_REAL_NOW = _clock_mod.now
_CLOCK_REAL_TODAY = _clock_mod.today
_CLOCK_REAL0 = _CLOCK_REAL_NOW()


def _frozen_now():
    return _CLOCK_ANCHOR + (_CLOCK_REAL_NOW() - _CLOCK_REAL0)


def _apply_frozen_clock():
    # today() reads now() at call time so tests that mock.patch app.core.clock.now move both.
    _clock_mod.now = _frozen_now
    _clock_mod.today = lambda: _clock_mod.now().date()  # noqa: E731


_apply_frozen_clock()


@pytest.fixture(scope="module", autouse=True)
def _freeze_business_clock(request):
    # Re-apply before every module: modules that importlib.reload(app.core.clock) (the clock's
    # own contract tests) would otherwise undo the freeze for the rest of the process. A module
    # can opt out with REAL_CLOCK = True (the clock's own tests need the real functions).
    if getattr(request.module, "REAL_CLOCK", False):
        # the clock's own contract tests: hand them the real functions, freeze again after
        _clock_mod.now = _CLOCK_REAL_NOW
        _clock_mod.today = _CLOCK_REAL_TODAY
        yield
        _apply_frozen_clock()
        return
    _apply_frozen_clock()
    yield

_DEFAULT_BACKUPS = _SESSION_TMP / "backups"
_DEFAULT_BACKUPS.mkdir(parents=True, exist_ok=True)


def _clear_throttle():
    """The login throttle lives in the login_throttle table (DB-backed), so a shared one-process
    database would leak waits across modules. A module that tore its own database down has nothing to clear."""
    import app.core.database as db_mod
    from app.models import LoginThrottle

    try:
        LoginThrottle.__table__.create(bind=db_mod.engine, checkfirst=True)
        with db_mod.SessionLocal() as db:
            db.query(LoginThrottle).delete()
            db.commit()
    except Exception:
        pass


def _reset_export_guard():
    """The export rate limit is per user id in process memory and every module seeds user 1,
    so one-process runs used to hit 429 in later modules. Fresh budget per module."""
    try:
        from app.core.guards import export_guard
        export_guard.reset()
    except Exception:
        pass


# PHARMACORE_* values a test module sets at import time (demo data, secret key, admin password, export burst,
# sweeper interval...). pytest imports every module of a shard before running any test, so one module's value
# used to apply to all of them (this is how a stray backup key once made unrelated tests write .enc files).
# Each module's import-time values are captured, undone after the import, and applied only while that module runs.
_MODULE_ENV: dict[str, dict[str, str | None]] = {}


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    if not isinstance(collector, pytest.Module):
        yield
        return
    before = {k: v for k, v in os.environ.items() if k.startswith("PHARMACORE_")}
    yield
    after = {k: v for k, v in os.environ.items() if k.startswith("PHARMACORE_")}
    delta = {k: after.get(k) for k in set(before) | set(after) if before.get(k) != after.get(k)}
    if delta:
        _MODULE_ENV[str(collector.path)] = delta
        for k in delta:
            if k in before:
                os.environ[k] = before[k]
            else:
                os.environ.pop(k, None)


@pytest.fixture(scope="module", autouse=True)
def _module_env(request):
    delta = _MODULE_ENV.get(str(request.path), {})
    saved = {k: os.environ.get(k) for k in delta}
    for k, v in delta.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    yield
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(scope="module", autouse=True)
def _isolate_module_state(request):
    import app.core.database as db_mod
    import app.modules.platform.api.backup_api as backup_api_mod
    import app.modules.platform.restore_service as restore_service_mod

    target = getattr(request.module, "TEST_BACKUP_DIR", _DEFAULT_BACKUPS)
    Path(target).mkdir(parents=True, exist_ok=True)
    db_mod.BACKUP_DIR = target
    backup_api_mod.BACKUP_DIR = target
    restore_service_mod.BACKUP_DIR = target
    # modules that imported BACKUP_DIR by name keep the pre-isolation value otherwise
    if hasattr(request.module, "BACKUP_DIR"):
        request.module.BACKUP_DIR = target

    _clear_throttle()
    _reset_export_guard()
    yield
    _clear_throttle()
    _reset_export_guard()


# Modules that test SQLite-only behaviour (PRAGMA statements, SQLite snapshot files, the SQLite
# restore runbook, safe_upgrade backing up through the sqlite path). They are skipped in the
# PostgreSQL run (PHARMACORE_TEST_PG) and keep running in the default SQLite run.
SQLITE_ONLY_MODULES = {
    "test_data_integrity": "uses PRAGMA foreign_keys to plant bad rows",
    "test_migration_env_review": "checks PRAGMA foreign_keys after a migration",
    "test_backup_temp_files": "inspects a SQLite snapshot file",
    "test_restore_drill_sqlite": "SQLite restore runbook",
    "test_safe_upgrade": "builds and backs up a SQLite database",
    "test_disk_full": "fills a SQLite file with PRAGMA max_page_count",
}


def pytest_collection_modifyitems(config, items):
    if not _PG_URL:
        return
    for item in items:
        reason = SQLITE_ONLY_MODULES.get(item.module.__name__.split(".")[-1])
        if reason:
            item.add_marker(pytest.mark.skip(reason=f"SQLite-only test ({reason})"))

# --- Stall instrumentation ---------------------------------------------------
# A test can hang below Python: inside a database driver, a C extension, or a socket read that never
# returns. pytest-timeout's signal handler cannot fire there, because the signal is only handled once the
# interpreter is running Python bytecode again. The job log then ends at the test name with nothing after
# it, which is exactly what happened in shard 5 (#1374). faulthandler dumps every thread's stack, and the C
# frame the main thread is blocked in, straight to the real stderr on a timer, so the next stall of that
# shape names its own location instead of costing a run.
#
# On by default. PHARMACORE_TEST_STALL_DUMP_SECONDS=0 turns it off for a run that is deliberately slow.
_STALL_DUMP_SECONDS = int(os.environ.get("PHARMACORE_TEST_STALL_DUMP_SECONDS", "300"))
# The real stderr, never pytest's captured one: a captured stream is buffered in Python, and a process
# killed at its wall never flushes it.
_STALL_STREAM = sys.__stderr__ or sys.stderr


def pytest_configure(config):
    if _STALL_DUMP_SECONDS > 0:
        faulthandler.enable(file=_STALL_STREAM)
        faulthandler.dump_traceback_later(_STALL_DUMP_SECONDS, repeat=True, file=_STALL_STREAM)


def pytest_unconfigure(config):
    faulthandler.cancel_dump_traceback_later()
