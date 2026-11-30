"""Racing leave creates for the same dates must make one leave (the others get leave_overlap)."""
import contextlib
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_race_leave_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'raceleave.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Leave  # noqa: E402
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


def leaves(user_id):
    db = SessionLocal()
    try:
        return db.query(Leave).filter(Leave.user_id == user_id).count()
    finally:
        db.close()


class RaceLeaveTests(unittest.TestCase):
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

    def test_same_dates_burst_makes_one_leave(self):
        body = {"user_id": 3, "date_from": "2026-03-02", "date_to": "2026-03-04", "kind": "vacation"}
        res = burst(lambda: self.c.post("/api/leaves", headers=self.h, json=body))
        codes = sorted(r.status_code for r in res)
        self.assertNotIn(500, codes, codes)
        self.assertEqual(codes.count(200), 1, codes)
        self.assertEqual(leaves(3), 1)


if __name__ == "__main__":
    unittest.main()
