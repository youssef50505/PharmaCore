"""Shared test isolation for running the whole suite in one process.

Every test file sets DATABASE_URL at import time, but the SQLAlchemy engine binds only once
(to whichever file is imported first). Files also redirect module-level paths and keep
in-memory state (login throttle). This file makes a single-process run behave like the
per-file runs CI does:

* the first import binds to a throwaway temporary database, never backend/data/pharmacore.db;
* before every test module, the backup directory (in app.database and the admin router) is reset
  to a temp folder, or to the module's own TEST_BACKUP_DIR if it declares one;
* the in-memory login throttle is cleared before every module.
"""
import os
import sys
import tempfile
from pathlib import Path

_SESSION_TMP = Path(tempfile.mkdtemp(prefix="pharmacore_suite_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(_SESSION_TMP / 'suite.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

_DEFAULT_BACKUPS = _SESSION_TMP / "backups"
_DEFAULT_BACKUPS.mkdir(parents=True, exist_ok=True)


@pytest.fixture(scope="module", autouse=True)
def _isolate_module_state(request):
    import app.database as db_mod
    import app.routers.admin as admin_mod
    import app.security as sec

    target = getattr(request.module, "TEST_BACKUP_DIR", _DEFAULT_BACKUPS)
    Path(target).mkdir(parents=True, exist_ok=True)
    db_mod.BACKUP_DIR = target
    admin_mod.BACKUP_DIR = target
    sec._FAILED.clear()
    yield
    sec._FAILED.clear()
