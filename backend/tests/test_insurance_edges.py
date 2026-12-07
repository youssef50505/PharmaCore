"""Insurance edge cases: discounts, tax, loyalty, wallet fee, rounding, concurrent sales and settlements."""
import os
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_insedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'insedge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, SaleClaim, Shift, ShiftMember  # noqa: E402
from app.models import SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _set_shop_tax_rate(rate):
    """The shop's rate is the shop's setting, not the line's: a sale may not state a rate the shop does not have."""
    db = SessionLocal()
    try:
        row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
        if row is None:
            db.add(SystemSetting(key="tax_rate", value=str(rate)))
        else:
            row.value = str(rate)
        db.commit()
    finally:
        db.close()


class InsuranceEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            db.query(MedicineBatch).filter(MedicineBatch.medicine_id == cls.med_id).update({MedicineBatch.quantity: 100000})
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setup_policy(self, pct, limit=None):
        type(self).n += 1
        co = self.c.post("/api/insurance/companies", headers=self.h, json={"name_en": f"E{self.n}", "default_coverage_pct": pct}).json()["id"]
        cu = self.c.post("/api/customers", headers=self.h, json={"name_en": f"EC{self.n}", "phone": f"0150000{self.n:04d}", "address": "12 Nile Street"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cu}/policies", headers=self.h, json={"company_id": co, "per_invoice_limit": limit}).json()["id"]
        return co, cu, pol

    def sell(self, cu, pol, **extra):
        body = {"branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000, "insurance_policy_id": pol,
                "items": [{"medicine_id": self.med_id, "quantity": 3}], **extra}
        r = _set_shop_tax_rate(body.get("tax_rate", 0))
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_the_two_shares_always_add_up_to_the_total_whatever_the_rounding(self):
        for pct in (33.33, 12.5, 66.67, 99.99, 0.01, 100):
            _, cu, pol = self.setup_policy(pct)
            for extra in ({}, {"tax_rate": 14}, {"discount_amount": 1.07}, {"tax_rate": 14, "discount_amount": 2.33}):
                s = self.sell(cu, pol, **extra)
                ins = s["insurance"]
                self.assertEqual(Decimal(str(ins["company_share"])) + Decimal(str(ins["customer_share"])), Decimal(str(s["total_amount"])), (pct, extra))

    def test_wallet_fee_is_on_the_customer_share_only(self):
        _, cu, pol = self.setup_policy(50)
        # a cash sale first, to learn this basket's customer share: the wallet leg cannot be paid above what is due
        # (#1486), and the fee is part of what it pays, so the wallet tender is the share plus its own 1%
        first = self.sell(cu, pol)
        cust = Decimal(str(first["insurance"]["customer_share"]))
        fee = (cust * Decimal("0.01")).quantize(Decimal("0.01"))
        plain = self.sell(cu, pol, payment_method="wallet", amount_paid=str(cust + fee))
        self.assertEqual(Decimal(str(plain["wallet_fee"])), fee)
        self.assertEqual(Decimal(str(plain["insurance"]["customer_share"])), cust)
        # 1% of the customer's half, not of the invoice: the company share is never charged a wallet fee
        self.assertNotEqual(fee, (Decimal(str(first["total_amount"])) * Decimal("0.01")).quantize(Decimal("0.01")))

    def test_loyalty_redemption_and_insurance_together(self):
        _, cu, pol = self.setup_policy(80)
        db = SessionLocal()
        try:
            db.get(Customer, cu).loyalty_points = 20
            db.commit()
        finally:
            db.close()
        s = self.sell(cu, pol, redeem_loyalty_points=10)
        ins = s["insurance"]
        self.assertEqual(Decimal(str(ins["company_share"])) + Decimal(str(ins["customer_share"])), Decimal(str(s["total_amount"])))

    def test_concurrent_insured_sales_each_get_their_own_claim(self):
        co, cu, pol = self.setup_policy(70)
        results = []

        def go():
            results.append(TestClient(app).post("/api/sales", headers=self.h, json={
                "branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000, "insurance_policy_id": pol,
                "items": [{"medicine_id": self.med_id, "quantity": 1}]}).status_code)

        threads = [threading.Thread(target=go) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(results.count(200), 6, results)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(SaleClaim).filter(SaleClaim.company_id == co).count(), 6)
        finally:
            db.close()

    def test_concurrent_settlements_never_overpay(self):
        co, cu, pol = self.setup_policy(100)
        s = self.sell(cu, pol, amount_paid=0)
        owed = s["insurance"]["company_share"]
        codes = []

        def go():
            codes.append(TestClient(app).post(f"/api/insurance/companies/{co}/settlements", headers=self.h, json={"amount": owed}).status_code)

        threads = [threading.Thread(target=go) for _ in range(5)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(codes), [200, 400, 400, 400, 400], codes)
        st = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h).json()
        self.assertEqual(st["totals"]["outstanding"], 0)

    def test_a_retried_settlement_with_the_same_key_is_recorded_once(self):
        co, cu, pol = self.setup_policy(100)
        a = self.sell(cu, pol, amount_paid=0)
        b = self.sell(cu, pol, amount_paid=0)
        each = a["insurance"]["company_share"]
        hdr = {**self.h, "Idempotency-Key": f"settle-{co}-1"}
        first = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=hdr, json={"amount": each, "reference": "TRX"})
        again = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=hdr, json={"amount": each, "reference": "TRX"})
        self.assertEqual((first.status_code, again.status_code), (200, 200), again.text)
        self.assertEqual(again.headers.get("Idempotent-Replayed"), "true")
        self.assertEqual(again.json()["id"], first.json()["id"])
        st = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h).json()
        self.assertEqual(len(st["settlements"]), 1)
        self.assertAlmostEqual(st["totals"]["settled"], each, places=2)
        self.assertAlmostEqual(st["totals"]["outstanding"], b["insurance"]["company_share"], places=2)
        other = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=hdr, json={"amount": each + 1})
        self.assertEqual(other.status_code, 422)
        self.assertEqual(other.json()["code"], "idempotency_key_reused")

    def test_an_amount_that_rounds_to_zero_or_an_unknown_method_is_refused(self):
        co, cu, pol = self.setup_policy(100)
        self.sell(cu, pol, amount_paid=0)
        tiny = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.h, json={"amount": 0.004})
        self.assertEqual(tiny.status_code, 400, tiny.text)
        self.assertEqual(tiny.json()["code"], "settlement_amount_invalid")
        odd = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.h, json={"amount": 1, "method": "barter"})
        self.assertEqual(odd.status_code, 400, odd.text)
        self.assertEqual(odd.json()["code"], "settlement_method_invalid")
        st = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h).json()
        self.assertEqual(st["settlements"], [])
        for m in ("cash", "bank", "cheque"):
            self.assertEqual(self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.h, json={"amount": 1, "method": m}).status_code, 200, m)

    def test_concurrent_debt_payments_never_take_more_than_the_debt(self):
        cu = self.c.post("/api/customers", headers=self.h, json={"name_en": "Debtor", "phone": "01599990000", "address": "12 Nile Street"}).json()["id"]
        sale = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": cu, "payment_method": "credit", "amount_paid": 0,
                                                               "items": [{"medicine_id": self.med_id, "quantity": 1}]}).json()
        owed = sale["total_amount"]
        codes = []

        def go():
            codes.append(TestClient(app).post(f"/api/customers/{cu}/payments", headers=self.h, json={"amount": owed, "method": "card", "branch_id": 1}).status_code)

        threads = [threading.Thread(target=go) for _ in range(5)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(codes), [200, 400, 400, 400, 400], codes)
        db = SessionLocal()
        try:
            self.assertEqual(float(db.get(Customer, cu).debt_balance), 0.0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
