"""Racing creates must end in one row plus a clean 4xx, never a 500 (unique violation) or two open shifts."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_race_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'race.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app import security as sec  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Shift, User  # noqa: E402
from app.seed import seed_database  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def count(model, *conds):
    db = SessionLocal()
    try:
        return db.query(model).filter(*conds).count()
    finally:
        db.close()


def burst(fn, n=8):
    out, gate = [], threading.Barrier(n)

    def go():
        gate.wait()
        out.append(fn())

    ts = [threading.Thread(target=go) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


@app.get("/api/_test/unique-violation")
def _raise_unique():
    raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed: users.username"))


class RaceUniqueCreateTests(unittest.TestCase):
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

    def test_unique_violation_is_a_409_with_request_id(self):
        r = self.c.get("/api/_test/unique-violation")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("request_id", r.json())
        self.assertNotIn("UNIQUE", r.text)  # no SQL text leaks to the client

    def test_same_username_burst_makes_one_user_and_no_500(self):
        body = {"username": "racer.one", "password": "Passw0rd!x", "full_name_en": "Racer", "full_name_ar": "راسر", "role": "assistant", "branch_id": 1}
        res = burst(lambda: self.c.post("/api/users", headers=self.h, json=body))
        codes = sorted(r.status_code for r in res)
        self.assertNotIn(500, codes, codes)
        self.assertEqual(count(User, User.username == "racer.one"), 1, [r.text for r in res][:2])

    def test_same_branch_code_burst_makes_one_branch_and_no_500(self):
        body = {"name_en": "Race", "name_ar": "سباق", "code": "RACE1"}
        res = burst(lambda: self.c.post("/api/branches", headers=self.h, json=body))
        codes = sorted(r.status_code for r in res)
        self.assertNotIn(500, codes, codes)
        self.assertEqual(count(Branch, Branch.code == "RACE1"), 1)

    def test_shift_open_burst_leaves_one_open_shift(self):
        res = burst(lambda: self.c.post("/api/shifts/open", headers=self.h, json={"opening_cash": 100}))
        codes = sorted(r.status_code for r in res)
        self.assertNotIn(500, codes, codes)
        self.assertEqual(codes.count(200), 1, codes)
        self.assertEqual(count(Shift, Shift.status == "open"), 1)


if __name__ == "__main__":
    unittest.main()
