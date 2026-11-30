"""Credit sales earn loyalty points on the paid part only."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_creditloyalty_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'creditloyalty.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CreditLoyaltyTests(unittest.TestCase):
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

    def sale(self, method, paid, qty=10):
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": self.cust_id, "payment_method": method,
                                                            "items": [{"medicine_id": self.med_id, "quantity": qty}], "amount_paid": paid})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_credit_sale_earns_points_on_the_paid_part_only(self):
        unpaid = self.sale("credit", 0)
        self.assertGreaterEqual(unpaid["total_amount"], 20)
        self.assertEqual(unpaid["loyalty_points_earned"], 0)
        part = self.sale("credit", 40)
        self.assertEqual(part["loyalty_points_earned"], int(min(40, part["total_amount"]) // 20))
        cash = self.sale("cash", 100000)
        self.assertEqual(cash["loyalty_points_earned"], int(cash["total_amount"] // 20))


if __name__ == "__main__":
    unittest.main()
