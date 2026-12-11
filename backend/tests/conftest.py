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

# The environment itself lives in tests/_env.py, imported by tests/__init__.py, so a run that never
# touches pytest (python -m unittest tests.test_x) starts with the same database and demo data.
from tests._env import PG_URL as _PG_URL, SESSION_TMP as _SESSION_TMP  # noqa: E402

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
    # Every connection this module opened goes back to the pool or dies here. On PostgreSQL that is what
    # releases the locks it was still holding, so the next module's DDL cannot queue behind a session that
    # nobody is using any more.
    _dispose_engine()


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

# --- A bounded lock wait on the per-module DDL, and no session left holding a lock --------------
# Every module in this suite drops and recreates the whole schema in setUpClass. On PostgreSQL that is 82
# rounds of DROP TABLE and CREATE TABLE, and each needs ACCESS EXCLUSIVE, which queues behind any lock at
# all - including one held by a session another module left open, or left idle in transaction. That wait is
# unbounded, writes no WAL, and is invisible to pytest-timeout, which is how a CI shard sat at its
# 30-minute wall with an empty log and a silent database.
#
# Two things here, and they are the smallest honest version: every DDL statement now carries a bounded lock
# wait and, when the bound is hit, fails naming the session that is holding the lock; and every module's
# connections are disposed before the next module's DDL, so a finished module cannot leave a lock behind.
import re as _re  # noqa: E402
import time as _time  # noqa: E402
import warnings as _warnings  # noqa: E402

from sqlalchemy import text as _text  # noqa: E402
from sqlalchemy.exc import OperationalError as _OperationalError  # noqa: E402

import app.core.database as _db  # noqa: E402

LOCK_TIMEOUT = os.environ.get("PHARMACORE_TEST_LOCK_TIMEOUT", "15s")
# A bound has to be one PostgreSQL enforces itself, on the connection the DDL actually runs on. lock_timeout was
# believed to be enough until a shard sat 83 minutes inside do_execute on a DROP TABLE waiting for a session that
# was idle in transaction: a bound that does not fire is not a bound (#2678). statement_timeout aborts the statement
# whatever it is waiting for, and the failure names the blockers either way.
DDL_TIMEOUT = os.environ.get("PHARMACORE_TEST_DDL_TIMEOUT", "180s")
SCHEMA_STATS = {"drop_all": 0, "create_all": 0, "ddl_waits_failed": 0, "disposals": 0, "terminated_backends": 0}


def _dispose_engine():
    """Drop every pooled connection. On PostgreSQL this releases locks a finished module still held."""
    try:
        _db.engine.dispose()
        SCHEMA_STATS["disposals"] += 1
    except Exception:
        pass



# Bounding the wait makes a leak loud. Terminating the leak makes it harmless. Immediately before a module's
# schema reset, every other backend that is merely sitting on this shard's own database is terminated, so a
# connection leaked by any file - today's or one written next month - cannot block the next module's
# drop_all at all. Three guards, any one of which would already keep this away from anything that matters:
# PostgreSQL only, because nothing else has backends to terminate; a database name matching
# pharmacore_suite_*, so a developer's own database or a real one can never be reached even if the
# environment is pointed at it by mistake; and never our own backend, never a session that is doing work -
# only sessions that are idle, idle in transaction included.
_TERMINATE_STALE = os.environ.get("PHARMACORE_TEST_TERMINATE_STALE_BACKENDS", "1") != "0"
# `pharmacore_suite_*` is the sharded suite, `pharmacore_alone_*` is the tests-alone lane (one file per process,
# one fresh database per file). Both are this repo's own throwaway databases and both need the cleanup below: the
# pattern used to name only the suite, so on the alone lane the guard quietly did nothing, a leaked idle-in-transaction
# session was never terminated, and the next schema reset waited on it with no bound (#2681).
SUITE_DATABASE = _re.compile(r"^pharmacore_(?:suite|alone)_[A-Za-z0-9_]+$")


def may_terminate_stale_backends(database) -> bool:
    """Whether this database is one we are allowed to clean up. Pure, so it is provable without PostgreSQL.

    Only this repo's own throwaway databases match: a bare `pharmacore`, `postgres`, `template1`, or anything with a
    space or a semicolon in it is never touched."""
    return bool(database) and bool(SUITE_DATABASE.match(str(database)))


def terminate_stale_backends() -> int:
    """Terminate every other idle session on this shard's own database. Returns how many were terminated.

    Each one terminated is reported as a warning naming its pid, its database and the statement it was sitting
    on. Terminating makes a leak harmless, which also makes it silent: the file that made it goes on leaking and
    nothing ever says so. The warning is what keeps a leak visible now that nothing hangs on it (#1374).
    """
    if not _PG_URL or not _TERMINATE_STALE:
        return 0
    leaked, killed, terminated = {}, [], 0
    try:
        with _db.engine.connect() as conn:
            database = conn.execute(_text("SELECT current_database()")).scalar()
            if not may_terminate_stale_backends(database):
                return 0
            leaked = {row[0]: row for row in conn.execute(_text(
                "SELECT pid, datname, state, left(coalesce(query, ''), 160) FROM pg_stat_activity"
                " WHERE datname = current_database()"
                "   AND pid <> pg_backend_pid()"
                "   AND backend_type = 'client backend'"
                "   AND state LIKE 'idle%'"
            )).all()}
            if leaked:
                # the same guards again in the statement that kills, so a session that started work in between
                # is left alone: only what is still idle at the moment of the kill is terminated
                killed = conn.execute(_text(
                    "SELECT pid, pg_terminate_backend(pid) FROM pg_stat_activity"
                    " WHERE pid = ANY(:pids)"
                    "   AND datname = current_database()"
                    "   AND backend_type = 'client backend'"
                    "   AND state LIKE 'idle%'"
                ), {"pids": list(leaked)}).all()
                terminated = sum(1 for _pid, was_killed in killed if was_killed)
            conn.commit()
    except Exception:  # a cleanup that cannot run must never be the reason a test fails
        return 0
    if terminated:
        SCHEMA_STATS["terminated_backends"] += terminated
        _dispose_engine()  # the pool may still hold the dead sockets; let it reconnect lazily
        for pid, was_killed in killed:
            if was_killed and pid in leaked:
                _pid, datname, state, query = leaked[pid]
                _warnings.warn(
                    f"terminated a leaked session before drop_all: pid {pid} on {datname} ({state}) was "
                    f"sitting on: {query or '(no statement)'}",
                    stacklevel=2,
                )
    return terminated


def lock_blockers() -> str:
    """Who is waiting on a lock and who is holding it, in one line. Empty-ish when nobody is blocked."""
    if not _PG_URL:
        return "not PostgreSQL, so there is no lock to read"
    try:
        with _db.engine.connect() as conn:
            rows = conn.execute(_text(
                "SELECT pid, datname, state, wait_event_type, wait_event, "
                "       now() - state_change AS stuck_for, left(query, 160) AS query, "
                "       pg_blocking_pids(pid) AS blocked_by "
                "  FROM pg_stat_activity "
                " WHERE cardinality(pg_blocking_pids(pid)) > 0 OR state = 'idle in transaction'"
            )).all()
    except Exception as exc:  # the database may itself be the thing that is stuck
        return f"(could not read pg_stat_activity: {exc})"
    if not rows:
        return "(nothing blocked and nothing idle in transaction)"
    return " | ".join(str(tuple(row)) for row in rows)


def _bounded_ddl(fn, what: str):
    """Run one DDL call with the bounded wait, and name the holder when the bound is hit."""
    started = _time.time()
    try:
        return fn()
    except _OperationalError as exc:
        lowered = str(exc).lower()
        if "lock timeout" in lowered or "statement timeout" in lowered:
            SCHEMA_STATS["ddl_waits_failed"] += 1
            raise AssertionError(
                f"{what} waited {_time.time() - started:.1f}s for the database and gave up "
                f"(lock_timeout={LOCK_TIMEOUT}, statement_timeout={DDL_TIMEOUT}). Blocked by: {lock_blockers()}"
            ) from exc
        raise


def _ddl_connection():
    """A connection PostgreSQL will abort the DDL into after DDL_TIMEOUT, or None where there is nothing to bound.

    The reset runs on it, so the bound is the server's and does not depend on the cleanup having worked: the leak
    that hangs a reset may be one this suite is not allowed to terminate (#2678). The connection is a plain pooled
    one, exactly what the DDL would have used before: an AUTOCOMMIT connection made SQLAlchemy's own savepoints
    fail inside create_all, which this does not need and cannot afford.
    """
    if not _PG_URL:
        return None
    conn = _db.engine.connect()
    try:
        conn.exec_driver_sql(f"SET statement_timeout = '{DDL_TIMEOUT}'")
    except Exception:  # a database that does not know the setting is not a reason to fail a reset
        conn.close()
        return None
    return conn


def _bind_for_bounded_ddl(args, kwargs, conn):
    """(args, kwargs) that run the DDL on `conn`, whether the caller passed its bind positionally or by name.

    `metadata.drop_all(engine)` and `metadata.drop_all(bind=engine)` are both common, and adding a `bind` keyword to
    the first raises "got multiple values for argument 'bind'" - which is how this replacement first landed.
    """
    if args:
        return (conn,) + tuple(args[1:]), kwargs
    return args, {**kwargs, "bind": conn}


def _run_bounded_ddl(fn, args, kwargs, what: str):
    """Run one DDL call on a connection that carries the server-side bound.

    Only this suite's own shard database is rebound. A test that builds its own engine or connection keeps it: the
    bound is for the resets this conftest owns, not for somebody else's database.

    The DDL runs on a connection this function owns, so it commits it when it is done (an Engine bind would have
    committed it too) and leaves nothing half-applied when it is not. The bound itself is a session setting on a
    pooled connection: it is cleared and committed away before the connection goes home, and a connection whose
    reset fails is invalidated instead of being returned carrying a timeout nobody can trace (#2678).
    """
    bound = args[0] if args else kwargs.get("bind")
    if bound is not None and bound is not _db.engine:
        return _bounded_ddl(lambda: fn(*args, **kwargs), what)
    try:
        conn = _ddl_connection()
    except Exception:  # a pool that will not hand out a connection is the caller's failure to raise, not ours
        conn = None
    if conn is None:
        return _bounded_ddl(lambda: fn(*args, **kwargs), what)
    args, kwargs = _bind_for_bounded_ddl(args, kwargs, conn)
    try:
        try:
            result = _bounded_ddl(lambda: fn(*args, **kwargs), what)
        except BaseException:
            _settle_ddl_connection(conn, commit=False)
            raise
        _settle_ddl_connection(conn, commit=True)
        return result
    finally:
        conn.close()


def _settle_ddl_connection(conn, commit: bool) -> None:
    """Commit or roll back the DDL, clear the bound, and make sure the connection does not go home dirty."""
    try:
        if commit:
            conn.commit()
        else:
            conn.rollback()
        conn.exec_driver_sql("SET statement_timeout = '0'")
        conn.commit()  # a rollback would take the cleared setting with it
    except Exception:
        try:
            conn.invalidate()
        except Exception:
            pass


def _bound_the_ddl(metadata) -> None:
    """Every module's drop_all/create_all goes through the bounded wait and keeps a count."""
    real_drop_all = metadata.drop_all
    real_create_all = metadata.create_all

    def drop_all(*args, **kwargs):
        SCHEMA_STATS["drop_all"] += 1
        # Clear a leaked session before asking for the exclusive lock, not after waiting for it (#1374), and keep a
        # server-side bound for the case where the cleanup is not allowed to touch the session that holds it (#2678).
        terminate_stale_backends()
        return _run_bounded_ddl(real_drop_all, args, kwargs, "metadata.drop_all")

    def create_all(*args, **kwargs):
        SCHEMA_STATS["create_all"] += 1
        return _run_bounded_ddl(real_create_all, args, kwargs, "metadata.create_all")

    metadata.drop_all = drop_all
    metadata.create_all = create_all


if _PG_URL:
    from sqlalchemy import event as _event  # noqa: E402

    @_event.listens_for(_db.engine, "connect")
    def _bound_every_lock_wait(dbapi_connection, _record):  # pragma: no cover - needs PostgreSQL
        cursor = dbapi_connection.cursor()
        cursor.execute(f"SET lock_timeout = '{LOCK_TIMEOUT}'")
        cursor.close()

_bound_the_ddl(_db.Base.metadata)


def pytest_sessionfinish(session, exitstatus):
    if os.environ.get("PHARMACORE_TEST_SCHEMA_STATS"):
        print(
            "\nschema: drop_all_calls={drop_all} create_all_calls={create_all} "
            "disposals={disposals} ddl_waits_failed={ddl_waits_failed} "
            "terminated_backends={terminated_backends}".format(**SCHEMA_STATS)
        )


# --- Stall instrumentation ---------------------------------------------------
# A test can hang below Python: inside a database driver, a C extension, or a socket read that never
# returns. pytest-timeout's signal handler cannot fire there, because the signal is only handled once the
# interpreter is running Python bytecode again, so the job log ends at the test name with nothing after it
# and the postgres container goes silent (#1374). faulthandler dumps every thread's stack, and the C frame
# the main thread is blocked in, straight to the real stderr, which is the only thing that has ever made a
# stall of that shape readable.
#
# Off unless a run asks for it, and only the PostgreSQL shard asks (PHARMACORE_TEST_STALL_DUMP_SECONDS in
# ci.yml). That is deliberate: the dump is a timer thread walking every stack while other threads may be
# inside C code, and a diagnostic that can crash a job is worse than a hang we can already read from the
# postgres log. The shards that have never hung do not carry the risk.
#
# One dump, not a repeating one. A stall long enough to matter is caught by the first dump, and repeating
# it multiplies the exposure for no extra information.
#
# The clock runs per test, not per session (#2529). `dump_traceback_later` counts from the moment it is
# armed, so arming it once in `pytest_configure` measured the whole session: a shard that simply took
# longer than the interval - six suites running at once, a slow runner - got a dump on a run that was
# progressing the whole time, and the dump landed wherever a thread happened to be (inside bcrypt, inside
# a SQLAlchemy event) rather than on a stall. Three PostgreSQL jobs died that way in one evening, two of
# them with SIGSEGV, and a re-run went green: the alarm was measuring elapsed time, not a hang. Armed
# around one test's setup, call and teardown, the same interval means what it says - this test has not
# come back in N seconds.
_STALL_DUMP_SECONDS = int(os.environ.get("PHARMACORE_TEST_STALL_DUMP_SECONDS", "0"))
# The real stderr, never pytest's captured one: capture redirects descriptor 2 to a temp file that dies
# with the test, and a process killed at its wall never flushes a captured stream.
_STALL_STREAM = sys.__stderr__ or sys.stderr


@pytest.fixture(autouse=True)
def _returns_written_before_the_condition_field(monkeypatch, request):
    """Every return a test posts without saying what condition the goods came back in is read as `sellable` (#2014).

    The API refuses a return line that does not answer that question - that refusal is the point of the change, and
    the POS screen always sends one. But hundreds of existing tests post the older payload, the shape a client wrote
    before the field existed, and every return written before the field existed was restocked. The default belongs
    there, in the tests, and never in the app: the gate itself is covered by tests/test_return_condition_2014.py,
    which sets REAL_RETURN_CONDITION in its module so this fixture leaves it untouched.
    """
    if getattr(request.module, "REAL_RETURN_CONDITION", False):
        return
    from app.modules.pos import returns_service as _returns

    real = _returns._conditions

    def _with_the_old_default(payload, key):
        for line in payload.items:
            if not (getattr(line, "condition", "") or "").strip():
                line.condition = "sellable"
        return real(payload, key)

    monkeypatch.setattr(_returns, "_conditions", _with_the_old_default)


def pytest_configure(config):
    if _STALL_DUMP_SECONDS > 0:
        faulthandler.enable(file=_STALL_STREAM)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """Arm the stall dump for this one test, and disarm it when the test is over.

    The window covers setup, call and teardown, so a hang in a fixture is caught too. cancel first:
    faulthandler keeps one timer per process, and re-arming without cancelling would leave the previous
    test's deadline running."""
    if _STALL_DUMP_SECONDS <= 0:
        return (yield)
    faulthandler.cancel_dump_traceback_later()
    faulthandler.dump_traceback_later(_STALL_DUMP_SECONDS, repeat=False, file=_STALL_STREAM)
    try:
        return (yield)
    finally:
        faulthandler.cancel_dump_traceback_later()


def pytest_unconfigure(config):
    faulthandler.cancel_dump_traceback_later()
