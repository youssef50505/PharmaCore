"""Bug hunt: advances split into zero-money installments, and month fields that accept month 13/00."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_hunt_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'hunt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PayrollHuntTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.cashier = db.query(User).filter(User.username == "cashier").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_advance_never_has_a_zero_installment(self):
        r = self.c.post("/api/advances", headers=self.h, json={"user_id": self.cashier, "amount": 0.02, "advance_date": "2026-12-15", "installments": 3, "note": "tiny"})
        self.assertIn(r.status_code, (400, 422), r.text)
        ok = self.c.post("/api/advances", headers=self.h, json={"user_id": self.cashier, "amount": 0.03, "advance_date": "2026-12-15", "installments": 3, "note": "tiny ok"})
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertTrue(all(i["amount"] > 0 for i in ok.json()["schedule"]))

    def test_odd_split_adds_up_and_last_is_not_smaller_than_zero(self):
        r = self.c.post("/api/advances", headers=self.h, json={"user_id": self.cashier, "amount": 100, "advance_date": "2026-12-15", "installments": 7, "note": "seven"})
        self.assertEqual(r.status_code, 200)
        amounts = [i["amount"] for i in r.json()["schedule"]]
        self.assertAlmostEqual(sum(amounts), 100, places=2)
        self.assertEqual(r.json()["schedule"][-1]["period"], "2027-06")

    def test_month_must_be_01_to_12(self):
        for bad in ("2026-13", "2026-00"):
            r = self.c.put("/api/payroll/bonus", headers=self.h, json={"user_id": self.cashier, "month": bad, "amount": 10})
            self.assertEqual(r.status_code, 422, bad)
            r = self.c.post("/api/advances/settle", headers=self.h, json={"period": bad})
            self.assertEqual(r.status_code, 422, bad)
        r = self.c.put("/api/payroll/bonus", headers=self.h, json={"user_id": self.cashier, "month": "2026-12", "amount": 10})
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
