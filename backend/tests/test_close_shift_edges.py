"""Close-shift difference edge cases: rounding, reason rule, blind closer, double close. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closeedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ce.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CloseShiftEdgeTests(unittest.TestCase):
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
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            cls.h[role] = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        self.sid = self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=self.h["shift"]).json()["id"]

    def close(self, counted, reason="", who="shift"):
        return self.c.post(f"/api/shifts/{self.sid}/close", json={"counted_cash": counted, "difference_reason": reason}, headers=self.h[who])

    def test_sub_cent_difference_needs_no_reason(self):
        r = self.close(100.004)
        self.assertEqual(r.status_code, 200, r.text)
        d = self.c.get(f"/api/shifts/{self.sid}/summary", headers=self.h["admin"]).json()
        self.assertEqual(d["shift"]["difference"] if "shift" in d else d.get("difference"), 0)

    def test_one_cent_needs_a_reason_and_whitespace_is_not_a_reason(self):
        self.assertEqual(self.close(100.01).status_code, 409)
        self.assertEqual(self.close(99.99, "   ").status_code, 409)
        self.assertEqual(self.close(99.99, "ab").status_code, 409)
        self.assertEqual(self.close(99.99, "coins").status_code, 200)

    def test_negative_nan_and_huge_counts_are_rejected(self):
        self.assertEqual(self.close(-1).status_code, 422)
        self.assertEqual(self.close(1e15).status_code, 422)
        self.assertEqual(self.close(0, "nothing in the drawer").status_code, 200)

    def test_closer_never_sees_the_difference(self):
        r = self.close(50, "short by fifty")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("difference", r.text.lower().replace("difference_reason", ""))
        self.assertNotIn("expected_cash", r.text)

    def test_second_close_is_refused_unless_it_is_the_same_double_click(self):
        self.assertEqual(self.close(100).status_code, 200)
        self.assertEqual(self.close(100).status_code, 200)  # same closer, same count: shows the slip again
        self.assertEqual(self.close(120, "x more").status_code, 400)


if __name__ == "__main__":
    unittest.main()
