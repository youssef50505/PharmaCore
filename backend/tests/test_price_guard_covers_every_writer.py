"""The selling-price limit belongs to the field, not to the medicine form (#1969 follow-up).

The guard was a call inside the form's update service, so it protected one code path and every other writer of
`Medicine.selling_price` walked around it by construction. Measured on main: a purchase receipt with
`update_default_selling_price` moved a price from 100.00 to 320.00, returned 200, wrote **zero** rows into
`medicine_price_history`, and did it for a pharmacist as readily as for the owner.

This file pins the receipt: it is a writer of the selling price like any other, so it answers to the same limit, the
same refusal and the same trace.

Scope: this is the DEFAULT selling price. The batch price is a second writer (`purchases_service.py:667`) and it does
reach the customer - `pos/sales_service.py:290` charges `batch.selling_price` when `pricing_policy == "batch_price"` -
but the default policy is `default_price`, so no shop runs on it today. That writer has no limit and no history row
either; it is a separate issue, not this fix.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_priceguard_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'guard.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, MedicinePriceHistory, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PriceGuardCoversEveryWriterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="GUARD MED", name_ar="دواء الحارس", barcode="GUARD-1", purchase_price=60.0,
                           selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="G-1", quantity=100,
                                 purchase_price=60.0, selling_price=100.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            supplier = Supplier(name_en="Guard Supplier", name_ar="مورد الحارس", phone="01000000000")
            db.add(supplier)
            db.commit()
            cls.med_id, cls.supplier_id = med.id, supplier.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {role: cls._login(role) for role in ("admin", "pharmacist")}
        r = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text

    @classmethod
    def _login(cls, role):
        password = {"admin": "admin123", "pharmacist": "pharma123"}[role]
        r = cls.c.post("/api/auth/login", json={"username": role, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def order(self, role, cost=60.0):
        r = self.c.post("/api/purchases", headers=self.h[role], json={
            "supplier_id": self.supplier_id, "branch_id": 1,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 10, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        got = self.c.get("/api/purchases", headers=self.h[role])
        self.assertEqual(got.status_code, 200, got.text)
        po = next(p for p in got.json() if p["id"] == po_id)
        return po_id, po["items"][0]["id"]

    def receive(self, role, po_id, item_id, price, approve=False, cost=60.0):
        return self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h[role], json={"items": [{
            "item_id": item_id, "quantity_received": 5, "batch_number": f"R-{po_id}",
            "expiry_date": str(clock.today() + timedelta(days=300)),
            "update_default_selling_price": True, "new_default_selling_price": price,
            "approve_price_change": approve}]})

    def price_and_trace(self):
        db = SessionLocal()
        try:
            price = float(db.query(Medicine).filter(Medicine.id == self.med_id).one().selling_price)
            rows = (db.query(MedicinePriceHistory)
                    .filter(MedicinePriceHistory.medicine_id == self.med_id).all())
            return price, [(r.field, float(r.old_value), float(r.new_value), r.source) for r in rows]
        finally:
            db.close()

    def test_a_receipt_cannot_raise_the_price_past_the_limit(self):
        """100.00 -> 320.00 on a 25% shop: refused, and nothing recorded, because nothing moved."""
        po_id, item_id = self.order("pharmacist")
        r = self.receive("pharmacist", po_id, item_id, 320.0)
        self.assertEqual(422, r.status_code, r.text)
        self.assertEqual("price_change_needs_approval", r.json().get("code"), r.text)
        price, trace = self.price_and_trace()
        self.assertEqual(100.0, price, "a refused receipt must not move the price")
        self.assertEqual([], trace, f"a refused receipt wrote a price-history row: {trace}")

    def test_a_pharmacist_cannot_flip_the_approval_switch(self):
        po_id, item_id = self.order("pharmacist")
        r = self.receive("pharmacist", po_id, item_id, 320.0, approve=True)
        self.assertEqual(403, r.status_code, r.text)
        self.assertEqual("price_change_needs_owner", r.json().get("code"), r.text)

    def test_the_owner_can_approve_it_and_the_move_is_recorded_with_its_source(self):
        po_id, item_id = self.order("admin")
        r = self.receive("admin", po_id, item_id, 320.0, approve=True)
        self.assertEqual(200, r.status_code, r.text)
        price, trace = self.price_and_trace()
        self.assertEqual(320.0, price)
        # Two fields move here and both are recorded: the medicine's default price, and the new lot's own price,
        # which inherits that figure when the receipt updates the default (#2385: the lot's price used to be written
        # by the receipt itself, with no row at all). Same decision, two fields - so two rows, both source="receive".
        self.assertEqual([("batch_selling_price", 100.0, 320.0, "receive"),
                          ("selling_price", 100.0, 320.0, "receive")], trace,
                         f"the move must be recorded, with where it came from: {trace}")


    def test_the_receipt_tells_the_screen_about_the_move_it_made(self):
        """A receipt that moves the selling price and leaves the cost alone still has to report the move.

        Measured before the fix: 80.00 -> 320.00 with `price_changes: []` in the 200 answer, so the till printed the
        old price and nothing on the screen disagreed with it. The list now carries the row the guard wrote.
        """
        before, _ = self.price_and_trace()
        target = round(before * 1.1, 2)  # inside the 25% limit, so no approval is needed for the move itself
        po_id, item_id = self.order("admin")
        r = self.receive("admin", po_id, item_id, target)
        self.assertEqual(200, r.status_code, r.text)
        moves = r.json()["price_changes"]
        self.assertTrue(moves, "the receipt moved the selling price and told the screen nothing")
        self.assertEqual(before, moves[0]["old_selling_price"])
        self.assertEqual(target, moves[0]["new_selling_price"])
        self.assertEqual("receive", moves[0]["price_change_source"])
        price, trace = self.price_and_trace()
        self.assertEqual(target, price)
        self.assertIn(("selling_price", before, target, "receive"), trace)


if __name__ == "__main__":
    unittest.main()
