"""Racing rota writes must not leave overlapping duplicate slots (they double the scheduled hours)."""
import contextlib
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_race_rota_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'racerota.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import RotaEntry  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def burst(fn, n=8):
    out, gate = [], threading.Barrier(n)

    def go():
        gate.wait()
        out.append(fn())

    ts = [threading.Thread(target=go) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


def slots(user_id):
    db = SessionLocal()
    try:
        return db.query(RotaEntry).filter(RotaEntry.user_id == user_id).count()
    finally:
        db.close()


class RaceRotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        cls.h = login(cls.c, "admin", "admin123")

    def test_same_slot_burst_makes_one_slot(self):
        body = {"user_id": 3, "weekday": 1, "start_time": "09:00", "end_time": "17:00"}
        res = burst(lambda: self.c.post("/api/rota", headers=self.h, json=body))
        codes = sorted(r.status_code for r in res)
        self.assertNotIn(500, codes, codes)
        self.assertEqual(codes.count(200), 1, codes)
        self.assertEqual(slots(3), 1)

    def test_overlapping_slots_burst_makes_one_slot(self):
        starts = ["08:00", "09:00", "10:00", "11:00", "12:00", "13:00"]
        it = iter(starts)
        lock = threading.Lock()

        def go():
            with lock:
                s = next(it)
            return self.c.post("/api/rota", headers=self.h, json={"user_id": 4, "weekday": 2, "start_time": s, "end_time": "18:00"})

        res = burst(go, n=len(starts))
        self.assertNotIn(500, [r.status_code for r in res])
        self.assertEqual(slots(4), 1)  # every start overlaps 18:00 end, so only one can exist


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class RaceRotaAcrossWorkersTests(RaceRotaTests):
    """Same bursts with the per-process WRITE_LOCK disabled, standing in for several PostgreSQL workers."""

    def run(self, result=None):
        with mock.patch("app.modules.hr.api.rota.WRITE_LOCK", contextlib.nullcontext(), create=True):
            return super().run(result)


if __name__ == "__main__":
    unittest.main()
