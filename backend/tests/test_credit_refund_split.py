"""Refunds and returns on a partly paid credit sale: the unpaid debt is cancelled first, the paid part goes back as cash."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_creditrefund_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'creditrefund.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CreditRefundSplitTests(unittest.TestCase):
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

    def closing_cash(self):
        from app.core import clock
        r = self.c.get(f"/api/finance/daily-closing?branch_id=1&day={clock.today().isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["reconciliation"]["net_cash_recorded"]

    def debt(self):
        with SessionLocal() as db:
            return float(db.get(Customer, self.cust_id).debt_balance)

    def credit_sale(self, paid, qty=2):
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": self.cust_id, "payment_method": "credit",
                                                            "items": [{"medicine_id": self.med_id, "quantity": qty}], "amount_paid": paid})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_return_of_everything_cancels_the_debt_and_pays_back_the_down_payment_in_cash(self):
        expected_before = self.figures()["expected_cash"]
        closing_before = self.closing_cash()
        sale = self.credit_sale(paid=5)
        total = sale["total_amount"]
        self.assertGreater(total, 10)
        debt_before, cash_refunds_before = self.debt(), self.figures()["cash_refunds"]
        item = sale["items"][0]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": item["id"], "quantity": item["quantity"]}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(debt_before - self.debt(), total - 5, places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, 5, places=2)
        self.assertAlmostEqual(self.figures()["expected_cash"], expected_before, places=2)
        self.assertAlmostEqual(self.closing_cash(), closing_before, places=2)

    def test_small_return_only_cancels_debt(self):
        sale = self.credit_sale(paid=5, qty=4)
        item = sale["items"][0]
        debt_before, cash_refunds_before = self.debt(), self.figures()["cash_refunds"]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        refund = r.json()["refund_amount"]
        self.assertLess(refund, sale["total_amount"] - 5)
        self.assertAlmostEqual(debt_before - self.debt(), refund, places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"], cash_refunds_before, places=2)

    def test_full_refund_pays_back_the_down_payment_in_cash(self):
        expected_before = self.figures()["expected_cash"]
        closing_before = self.closing_cash()
        sale = self.credit_sale(paid=5)
        cash_refunds_before = self.figures()["cash_refunds"]
        self.assertEqual(self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h).status_code, 200)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, 5, places=2)
        self.assertAlmostEqual(self.figures()["expected_cash"], expected_before, places=2)
        self.assertAlmostEqual(self.closing_cash(), closing_before, places=2)


if __name__ == "__main__":
    unittest.main()
