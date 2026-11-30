"""A down payment on a credit sale is cash in the drawer, so the expected cash at close includes it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_creditdrawer_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'creditdrawer.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CreditDownPaymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cust = Customer(name_en="Debtor", name_ar="مدين", phone="01000000077")
            db.add(cust)
            db.commit()
            cls.cust_id = cust.id
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def figures(self):
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]

    def test_down_payment_counts_as_cash(self):
        before = self.figures()["expected_cash"]
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": self.cust_id, "payment_method": "credit",
                                                            "items": [{"medicine_id": self.med_id, "quantity": 1}], "amount_paid": 5})
        self.assertEqual(r.status_code, 200, r.text)
        total = r.json()["total_amount"]
        paid = min(5, total)
        self.assertAlmostEqual(self.figures()["expected_cash"] - before, paid, places=2)

    def test_credit_sale_with_nothing_paid_adds_no_cash(self):
        before = self.figures()["expected_cash"]
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": self.cust_id, "payment_method": "credit",
                                                            "items": [{"medicine_id": self.med_id, "quantity": 1}], "amount_paid": 0})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.figures()["expected_cash"], before, places=2)


if __name__ == "__main__":
    unittest.main()
