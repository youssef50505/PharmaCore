"""POS: only cash can be handed back as change, so a card, wallet or instapay leg cannot be above the bill.

Paid 100.00 by card on a 68.00 invoice used to complete: `sale_payments` booked card 100.00, the drawer lost the
32.00 it printed as change, and the customer's card was charged 32.00 the shop never sold. Issue #1486.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_overpay_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'op.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SalePayment, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class OverpayNotCashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # a stocked medicine priced at 68.00, and the shop's tax rate is 0, so the bill is exactly 68.00
            m = db.query(Medicine).filter(Medicine.requires_prescription == False).first()  # noqa: E712
            m.selling_price = 68.0
            db.commit()
            cls.med_id = m.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        probe = cls.c.post("/api/sales", headers=cls.h, json={"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                                                             "items": [{"medicine_id": cls.med_id, "quantity": 1}]})
        assert probe.status_code == 200, probe.text
        assert probe.json()["total_amount"] == 68.0, probe.json()  # the bill every case below is rung against

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def ring(self, method, paid, payments=None, qty=1):
        body = {"branch_id": 1, "payment_method": method, "amount_paid": paid,
                "items": [{"medicine_id": type(self).med_id, "quantity": qty}]}
        if payments is not None:
            body["payments"] = [{"method": m, "amount": a} for m, a in payments]
        return self.c.post("/api/sales", headers=type(self).h, json=body)

    def sales_count(self):
        with SessionLocal() as db:
            return db.query(Sale).count(), db.query(SalePayment).count()

    def test_a_card_above_the_bill_is_refused_and_books_nothing(self):
        before = self.sales_count()
        r = self.ring("card", 100.0)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "payment_overpay_not_cash")
        self.assertRegex(r.json()["detail"], "[\u0600-\u06FF]")  # the cashier reads it in Arabic
        self.assertEqual(self.sales_count(), before)  # no sale, no payment row

    def test_wallet_and_instapay_above_the_bill_are_refused_too(self):
        for method in ("wallet", "instapay"):
            with self.subTest(method=method):
                r = self.ring(method, 100.0)
                self.assertEqual(r.status_code, 400, r.text)
                self.assertEqual(r.json()["code"], "payment_overpay_not_cash")

    def test_a_card_leg_above_the_bill_inside_a_split_is_refused(self):
        r = self.ring("cash", 0.0, payments=[("cash", 60), ("card", 200)])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "payment_overpay_not_cash")

    def test_a_split_that_lands_exactly_on_the_bill_completes(self):
        r = self.ring("cash", 0.0, payments=[("card", 40), ("cash", 28)])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertAlmostEqual(sale["total_amount"], 68.0, places=2)
        self.assertAlmostEqual(sale["change_amount"], 0.0, places=2)
        self.assertEqual(sale["payments"], [{"method": "card", "amount": 40.0}, {"method": "cash", "amount": 28.0}])

    def test_cash_can_still_overpay_and_take_change(self):
        r = self.ring("cash", 100.0)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["change_amount"], 32.0, places=2)


if __name__ == "__main__":
    unittest.main()
