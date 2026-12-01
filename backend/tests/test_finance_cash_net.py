"""Finance summary cash_net follows the documented cash view (accounting rule 4): only money actually received.
An insured sale brings in the customer's share, a credit sale its down payment, and a customer's debt payment is
money in. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cashnet_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cashnet.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class FinanceCashNetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        co = cls.c.post("/api/insurance/companies", headers=cls.h, json={"name_en": "CashNetCo"}).json()["id"]
        cls.cust = cls.c.post("/api/customers", headers=cls.h, json={"name_en": "CN", "phone": "01233334444", "address": "12 Nile Street"}).json()["id"]
        cls.pol = cls.c.post(f"/api/customers/{cls.cust}/policies", headers=cls.h, json={"company_id": co, "coverage_pct": 80}).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def cash_net(self):
        return self.c.get("/api/finance/summary?days=1", headers=self.h).json()["pnl"]["cash_net"]

    def sale(self, **extra):
        body = {"branch_id": 1, "customer_id": self.cust, "items": [{"medicine_id": self.med, "quantity": 2}], **extra}
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_insured_sale_brings_in_only_the_customer_share(self):
        before = self.cash_net()
        s = self.sale(payment_method="cash", amount_paid=100000, insurance_policy_id=self.pol)
        self.assertAlmostEqual(self.cash_net() - before, s["total_amount"] * 0.2, places=2)

    def test_b_credit_sale_brings_in_its_down_payment_and_debt_payment_is_money_in(self):
        before = self.cash_net()
        self.sale(payment_method="credit", amount_paid=50)
        self.assertAlmostEqual(self.cash_net() - before, 50.0, places=2)
        r = self.c.post(f"/api/customers/{self.cust}/payments", headers=self.h, json={"amount": 30, "method": "cash", "branch_id": 1})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.cash_net() - before, 80.0, places=2)

    def test_c_plain_cash_sale_still_counts_in_full(self):
        before = self.cash_net()
        s = self.sale(payment_method="cash", amount_paid=100000)
        self.assertAlmostEqual(self.cash_net() - before, s["total_amount"], places=2)


if __name__ == "__main__":
    unittest.main()
