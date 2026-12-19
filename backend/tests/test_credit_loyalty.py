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

    def points(self):
        db = SessionLocal()
        try:
            return int(db.query(Customer).filter(Customer.id == self.cust_id).first().loyalty_points or 0)
        finally:
            db.close()

    def debt(self):
        db = SessionLocal()
        try:
            return float(db.query(Customer).filter(Customer.id == self.cust_id).first().debt_balance or 0)
        finally:
            db.close()

    def test_the_sale_answer_carries_the_account_balance_before_and_after(self):
        # #1473: the slip the customer keeps has to say what he owes now and what he owed before this invoice, so the
        # checkout answer carries both, read from the row the sale itself just wrote
        before = self.debt()
        sale = self.sale("credit", 0, qty=1)
        self.assertEqual(sale["customer_debt_before"], before)
        self.assertEqual(sale["customer_debt_balance"], round(before + sale["total_amount"], 2))
        # a cash sale on the same account leaves the balance where it was and still reports it
        cash = self.sale("cash", 1000, qty=1)
        self.assertEqual(cash["customer_debt_before"], sale["customer_debt_balance"])
        self.assertEqual(cash["customer_debt_balance"], sale["customer_debt_balance"])

    def test_paying_the_debt_earns_the_points_the_sale_did_not(self):
        unpaid = self.sale("credit", 0)
        self.assertEqual(unpaid["loyalty_points_earned"], 0)
        before = self.points()
        amount = 100
        paid = self.c.post(f"/api/customers/{self.cust_id}/payments", headers=self.h,
                           json={"branch_id": 1, "amount": amount, "method": "cash"})
        self.assertEqual(200, paid.status_code, paid.text)
        self.assertEqual(amount // 20, paid.json()["loyalty_points_earned"])
        self.assertEqual(before + amount // 20, paid.json()["loyalty_points"])
        self.assertEqual(before + amount // 20, self.points())
        # the same key replays the payment without paying the points twice
        again = self.c.post(f"/api/customers/{self.cust_id}/payments", headers=self.h,
                            json={"branch_id": 1, "amount": amount, "method": "cash", "idempotency_key": "pay-1"})
        self.assertEqual(200, again.status_code, again.text)
        replay = self.c.post(f"/api/customers/{self.cust_id}/payments", headers=self.h,
                             json={"branch_id": 1, "amount": amount, "method": "cash", "idempotency_key": "pay-1"})
        self.assertEqual(200, replay.status_code, replay.text)
        self.assertEqual(again.json()["id"], replay.json()["id"])
        self.assertEqual(again.json()["loyalty_points"], self.points())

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
