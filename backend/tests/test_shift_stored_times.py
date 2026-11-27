"""scripts/shift_stored_times.py: dry run changes nothing, +N then -N restores the data, a second +N is refused."""
import importlib.util
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tzshift_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tz.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

import pytest  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app import models  # noqa: E402,F401
from app.core.database import Base  # noqa: E402

# Own throwaway SQLite database, whatever DATABASE_URL / PHARMACORE_TEST_PG point at.
engine = create_engine(f"sqlite:///{(TMP / 'own.db').as_posix()}", future=True)

spec = importlib.util.spec_from_file_location("shift_stored_times", BACKEND / "scripts" / "shift_stored_times.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def _audit_times():
    with engine.connect() as c:
        return [r[0] for r in c.execute(text("SELECT created_at FROM audit_logs ORDER BY id"))]


def setup_module(_):
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(text("INSERT INTO audit_logs (action, created_at) VALUES ('X', '2026-11-26 22:30:00.000000')"))
        c.execute(text("INSERT INTO audit_logs (action, created_at) VALUES ('Y', NULL)"))


def test_dry_run_changes_nothing():
    before = _audit_times()
    rep = mod.run(2, apply=False, bind=engine)
    assert rep["audit_logs.created_at"] == 1
    assert _audit_times() == before


def test_shift_rollback_and_double_run_guard():
    before = _audit_times()
    mod.run(2, apply=True, bind=engine)
    after = _audit_times()
    assert str(after[0]).startswith("2026-11-27 00:30")
    assert after[1] is None
    with pytest.raises(RuntimeError):
        mod.run(2, apply=True, bind=engine)
    mod.run(-2, apply=True, bind=engine)
    assert _audit_times() == before
    mod.run(2, apply=True, bind=engine)  # marker was removed by the rollback, so a fresh shift is allowed again
    mod.run(-2, apply=True, bind=engine)
