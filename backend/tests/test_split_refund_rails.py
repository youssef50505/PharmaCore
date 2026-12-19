"""Whole-invoice refund of a split-tender sale: the drawer gives back the cash the sale put in.

A split sale's drawer cash is its cash legs minus the change (split_cash_in). The refund must hand back
exactly that on the cash rail; the card/instapay/wallet legs go back on their own rails, never as cash.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_splitrefund_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'splitrefund.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core.clock import today as clock_today  # noqa: E402

PRICE = 130.0  # one box; a sale of 2 boxes totals 260.00 exactly


class SplitRefundRailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="Split Refund Med", name_ar="دواء مرتجع تقسيط", barcode="PHC-SPLITREF-01",
                           purchase_price=40.0, selling_price=PRICE, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SPLITREF-B1",
                                 expiry_date=clock_today() + timedelta(days=90), quantity=100,
                                 loose_units=0, initial_quantity=100, purchase_price=40.0, status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # This file prices at a zero rate on purpose: it measures how a split refund goes back per rail, not the
        # shop's VAT setting, so it pins the rate instead of inheriting it from the seed.
        assert cls.c.put("/api/settings", headers=cls.h, json={"settings": {"tax_rate": "0"}}).status_code == 200
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def figures(self):
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]

    def closing_cash(self):
        r = self.c.get(f"/api/finance/daily-closing?branch_id=1&day={clock_today().isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["reconciliation"]["net_cash_recorded"]

    def split_sale(self, legs):
        r = self.c.post("/api/sales", headers=type(self).h,
                        json={"branch_id": 1, "payment_method": "cash",
                              "items": [{"medicine_id": type(self).med_id, "quantity": 2}],
                              "amount_paid": 0,
                              "payments": [{"method": m, "amount": a} for m, a in legs]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(sale["total_amount"], 260.0)
        self.assertEqual(sale["change_amount"], 0.0)
        return sale

    def refund(self, sale_id):
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=type(self).h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_cash_majority_split_refund_hands_back_only_the_cash_leg(self):
        opening = self.figures()["expected_cash"]
        refunds_before = self.figures()["cash_refunds"]
        closing_before = self.closing_cash()
        sale = self.split_sale([("cash", 200), ("card", 60)])
        self.assertAlmostEqual(self.figures()["expected_cash"] - opening, 200.0, places=2)
        self.refund(sale["id"])
        # the 60 that arrived by card never entered the drawer; the refund must not take it out of the drawer
        self.assertAlmostEqual(self.figures()["expected_cash"], opening, places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - refunds_before, 200.0, places=2)
        self.assertAlmostEqual(self.closing_cash(), closing_before, places=2)

    def test_card_majority_split_refund_still_returns_the_cash_leg(self):
        opening = self.figures()["expected_cash"]
        refunds_before = self.figures()["cash_refunds"]
        sale = self.split_sale([("cash", 60), ("card", 200)])
        self.assertAlmostEqual(self.figures()["expected_cash"] - opening, 60.0, places=2)
        self.refund(sale["id"])
        # the largest leg was card, but the 60 cash leg did reach the drawer and goes back out of it
        self.assertAlmostEqual(self.figures()["expected_cash"], opening, places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - refunds_before, 60.0, places=2)

    def test_a_partial_return_on_three_rails_hands_back_the_whole_refund(self):
        """The rails of a partial return add up to the refund: 130.00 over three equal legs is 43.34 + 43.33 + 43.33.

        Every leg's share is rounded to the piaster, so the piastre left over has to land somewhere; dropping it makes
        the drawer and the card disagree with the return by a piaster."""
        sale = self.split_sale([("cash", 86.67), ("card", 86.67), ("instapay", 86.66)])
        item = sale["items"][0]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=type(self).h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertAlmostEqual(body["refund_amount"], 130.00, places=2)
        rails = body["rails"]
        self.assertEqual(set(rails), {"cash", "card", "instapay"})
        self.assertAlmostEqual(sum(rails.values()), 130.00, places=2)

    def test_single_tender_cash_refund_unchanged(self):
        opening = self.figures()["expected_cash"]
        r = self.c.post("/api/sales", headers=type(self).h,
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 260,
                              "items": [{"medicine_id": type(self).med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.figures()["expected_cash"] - opening, 260.0, places=2)
        self.refund(r.json()["id"])
        self.assertAlmostEqual(self.figures()["expected_cash"], opening, places=2)


if __name__ == "__main__":
    unittest.main()
