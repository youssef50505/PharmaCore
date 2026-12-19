"""The suite's environment, in one place, for whichever runner started the process.

`conftest.py` is a pytest plugin: nothing outside pytest imports it, so a file run with
`python -m unittest tests.test_x` started with no `DATABASE_URL` and no demo data - an empty database
and three failures that read like broken code. This module is imported by `tests/__init__.py`, which
both runners import before a test module, so the environment no longer depends on who started it.
"""
import os
import sys
import tempfile
from pathlib import Path

SESSION_TMP = Path(tempfile.mkdtemp(prefix="pharmacore_suite_"))
PG_URL = os.environ.get("PHARMACORE_TEST_PG")
if PG_URL:
    # PostgreSQL mode (opt-in, same convention as tests/test_smoke_postgres.py):
    # the whole suite shares one scratch PG database. Bind the engine NOW,
    # before any test module import - modules overwrite DATABASE_URL with their
    # own sqlite paths at import time, which only matters if the engine is not
    # created yet. Point PHARMACORE_TEST_PG at scratch data only.
    os.environ["DATABASE_URL"] = PG_URL
else:
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(SESSION_TMP / 'suite.db').as_posix()}")
# Demo data is off by default (known passwords); the suite logs in with the demo accounts.
os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")

_BACKEND = str(Path(__file__).resolve().parent.parent)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
# The suite's own helpers (`from support import login_headers`) are imported as top-level modules. pytest
# used to put tests/ on sys.path by itself because tests/ was not a package; now that it is one, the
# directory has to be on the path explicitly or those imports break for a single-file run.
_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)
