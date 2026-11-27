"""Shared test isolation for running the whole suite in one process.

Every test file sets DATABASE_URL at import time, but the SQLAlchemy engine binds only once
(to whichever file is imported first). Files also redirect module-level paths and keep
in-memory state (login throttle). This file makes a single-process run behave like the
per-file runs CI does:

* the first import binds to a throwaway temporary database, never backend/data/pharmacore.db;
* before every test module, the backup directory (in app.database and the admin router) is reset
  to a temp folder, or to the module's own TEST_BACKUP_DIR if it declares one;
* the DB-backed login throttle (login_throttle table) is cleared before every module.
"""
import os
import sys
import tempfile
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
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if _PG_URL:
    import app.database as _pg_engine_bind  # noqa: F401,E402

import pytest  # noqa: E402

_DEFAULT_BACKUPS = _SESSION_TMP / "backups"
_DEFAULT_BACKUPS.mkdir(parents=True, exist_ok=True)


@pytest.fixture(scope="module", autouse=True)
def _isolate_module_state(request):
    import app.database as db_mod
    import app.routers.backup_api as backup_api_mod
    from app.models import LoginThrottle

    def _clear_throttle():
        # login throttle lives in the login_throttle table now (DB-backed), so a shared
        # one-process database can leak waits across modules unless we clear it.
        # A module that tore its own database down already has nothing to clear.
        try:
            LoginThrottle.__table__.create(bind=db_mod.engine, checkfirst=True)
            with db_mod.SessionLocal() as db:
                db.query(LoginThrottle).delete()
                db.commit()
        except Exception:
            pass

    target = getattr(request.module, "TEST_BACKUP_DIR", _DEFAULT_BACKUPS)
    Path(target).mkdir(parents=True, exist_ok=True)
    db_mod.BACKUP_DIR = target
    backup_api_mod.BACKUP_DIR = target
    # modules that imported BACKUP_DIR by name keep the pre-isolation value otherwise
    if hasattr(request.module, "BACKUP_DIR"):
        request.module.BACKUP_DIR = target
    def _reset_export_guard():
        # the export rate limit is per user id in process memory, and every module seeds user 1,
        # so one-process runs used to hit 429 in later modules. Fresh budget per module.
        try:
            from app.guards import export_guard
            export_guard.reset()
        except Exception:
            pass

    _clear_throttle()
    _reset_export_guard()
    yield
    _clear_throttle()
    _reset_export_guard()
