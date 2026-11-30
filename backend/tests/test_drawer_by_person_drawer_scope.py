"""Per-person drawer breakdown must charge a return to the drawer that paid it, like the expected cash does.

A branch with two counters keeps one drawer per shift. A cash return tagged to another drawer used to show up in
this drawer's by-person refunds while the expected cash correctly ignored it, so the breakdown did not add up to
the drawer it belongs to. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bpdrawer_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bpdrawer.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Register, SaleReturn, Shift, ShiftCorrection, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "cashier": ("cashier", "cash123")}


class ByPersonDrawerScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.uid = {}, {}
        cls.branch = None
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.uid[role] = r.json()["user"]["id"]
            if role == "cashier":
                cls.branch = r.json()["user"]["branch_id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def test_a_return_of_another_drawer_stays_out_of_this_drawers_breakdown(self):
        """TC-SH-061: expected cash and the per-person breakdown agree about whose return it was."""
        db = SessionLocal()
        try:
            db.query(SaleReturn).delete()
            db.query(ShiftCorrection).delete()
            db.query(ShiftHandover).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(Register).delete()
            db.commit()
        finally:
            db.close()
        r = self.call("shift_manager", "POST", "/api/shifts/open", {"branch_id": self.branch, "opening_cash": 200})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        db = SessionLocal()
        try:
            db.add(SaleReturn(branch_id=self.branch, shift_id=shift_id + 1000, user_id=self.uid["cashier"],
                              refund_method="cash", refund_amount=40.0, reason="another counter",
                              created_at=clock.now()))
            db.commit()
        finally:
            db.close()
        body = self.call("admin", "GET", "/api/shifts/current").json()["shift"]
        self.assertEqual(body["id"], shift_id)
        self.assertAlmostEqual(body["figures"]["cash_refunds"], 0, places=2)
        self.assertAlmostEqual(body["figures"]["expected_cash"], 200, places=2)
        for person in body["by_person"]:
            self.assertAlmostEqual(person["cash_refunds"], 0, places=2,
                                   msg=f"{person['name']} was charged a return paid from another drawer")


if __name__ == "__main__":
    unittest.main()
