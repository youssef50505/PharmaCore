"""The shift summary's refusal has to say who can actually print it.

The guard is `can_see_shift_figures` (owner, shift managers and pharmacists, plus anyone the owner grants it to),
but the message said "Only the owner and shift managers", so a pharmacist printing it looked like a hole and a
refused cashier was told the wrong rule. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_summmsg_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'summmsg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "cashier": ("cashier", "cash123")}


class ShiftSummaryMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for model in (ShiftHandover, ShiftMember, Shift):
                db.query(model).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def _closed_shift(self) -> int:
        r = self.call("pharmacist", "POST", "/api/shifts/open", {"opening_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        self.assertEqual(self.call("pharmacist", "POST", f"/api/shifts/{shift_id}/close",
                                   {"counted_cash": 100}).status_code, 200)
        return shift_id

    def test_a_pharmacist_can_print_the_summary(self):
        shift_id = self._closed_shift()
        r = self.call("pharmacist", "GET", f"/api/shifts/{shift_id}/summary")
        self.assertEqual(r.status_code, 200, r.text)

    def test_the_refusal_names_everyone_the_guard_allows(self):
        shift_id = self._closed_shift()
        r = self.call("cashier", "GET", f"/api/shifts/{shift_id}/summary")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "shift_owner_only", r.json())
        detail = r.json()["detail"]
        for who in ("owner", "shift managers", "pharmacists"):
            self.assertIn(who, detail, f"the message has to name {who}: {detail}")


if __name__ == "__main__":
    unittest.main()
