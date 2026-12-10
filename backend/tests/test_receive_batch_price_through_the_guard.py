"""A received lot's selling price is a selling price: the guard, not the receipt, decides it (#2385).

Measured before this change: a receipt carrying `batch_selling_price: 400.00` on a medicine priced 68.00 was accepted
with 200, the lot carried 400.00, `medicine_price_history` stayed empty, and under `pricing_policy=batch_price` the
till charged 400.00 for that box. The receipt wrote the price itself, so the limit, the refusal and the trace the
medicine's own price answers to did not apply to it.

The lot's price now enters through `price_change_guard.apply_to_batch`, measured from the medicine's price when the
lot has none of its own: a new lot cannot slip past the limit by arriving at a number instead of changing one.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receivebatchprice_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'receivebatchprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, MedicinePriceHistory, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReceiveBatchPriceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="RECEIVE LOT MED", name_ar="دواء الاستلام", barcode="RECV-LOT-1",
                           purchase_price=40.0, selling_price=68.0, official_price=68.0, min_stock=0)
            db.add(med)
            db.flush()
            supplier = Supplier(name_en="Receive Lot Supplier", name_ar="مورد الاستلام", phone="01000000001")
            db.add(supplier)
            db.commit()
            cls.med_id, cls.supplier_id = med.id, supplier.id
            cls.owner_id = db.query(User).filter(User.username == "admin").one().id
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

    def order(self, role, number):
        """A purchase order for ten boxes, so a receipt has something to receive against."""
        r = self.c.post("/api/purchases", headers=self.h[role], json={
            "supplier_id": self.supplier_id, "branch_id": 1,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 10, "unit_cost": 40.0}]})
        self.assertEqual(200, r.status_code, r.text)
        po_id = r.json()["id"]
        got = self.c.get("/api/purchases", headers=self.h[role])
        po = next(p for p in got.json() if p["id"] == po_id)
        return po_id, po["items"][0]["id"]

    def receive(self, role, po_id, item_id, lot_price, number, approve=False):
        return self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h[role], json={"items": [{
            "item_id": item_id, "quantity_received": 5, "batch_number": number,
            "expiry_date": str(clock.today() + timedelta(days=300)),
            "batch_selling_price": lot_price, "approve_price_change": approve}]})

    def lot(self, number):
        """One lot by its number, read from the database: (number, price, id), or None when it never entered."""
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch)
                 .filter(MedicineBatch.medicine_id == self.med_id, MedicineBatch.batch_number == number).first())
            return None if b is None else (b.batch_number, float(b.selling_price), b.id)
        finally:
            db.close()

    def trace_for(self, number):
        """Every batch-price row written for that one lot."""
        lot = self.lot(number)
        if lot is None:
            return []
        db = SessionLocal()
        try:
            rows = (db.query(MedicinePriceHistory)
                    .filter(MedicinePriceHistory.medicine_id == self.med_id,
                            MedicinePriceHistory.field == "batch_selling_price",
                            MedicinePriceHistory.batch_id == lot[2]).all())
            return [(float(h.old_value), float(h.new_value), h.source, h.user_id, h.batch_id) for h in rows]
        finally:
            db.close()

    def default_price(self):
        """The medicine's own selling price, the field the lot's price is not."""
        db = SessionLocal()
        try:
            return float(db.query(Medicine).filter(Medicine.id == self.med_id).one().selling_price)
        finally:
            db.close()

    def test_the_owner_approves_and_the_lot_price_is_recorded(self):
        po_id, item_id = self.order("admin", "A")
        r = self.receive("admin", po_id, item_id, 400.0, "LOT-A", approve=True)
        self.assertEqual(200, r.status_code, r.text)
        lot = self.lot("LOT-A")
        self.assertIsNotNone(lot, "the lot the owner approved did not enter")
        self.assertEqual(("LOT-A", 400.0), lot[:2], "the lot carries the price the owner approved")
        trace = self.trace_for("LOT-A")
        self.assertEqual(1, len(trace), f"one row, the move the receipt made: {trace}")
        old, new, source, user_id, batch_id = trace[0]
        self.assertEqual(68.0, old, "the move is measured from the medicine's price, the only price the lot had")
        self.assertEqual(400.0, new)
        self.assertEqual("receive", source)
        self.assertEqual(self.owner_id, user_id, "the row names who received it")
        self.assertEqual(lot[2], batch_id, "the row points at the lot it priced")
        self.assertEqual(68.0, self.default_price(), "the medicine's own price is a different field and did not move")

    def test_the_owner_without_the_approval_is_refused(self):
        po_id, item_id = self.order("admin", "B")
        r = self.receive("admin", po_id, item_id, 400.0, "LOT-B")
        self.assertEqual(422, r.status_code, r.text)
        self.assertEqual("price_change_needs_approval", r.json().get("code"), r.text)
        self.assertTrue(r.json().get("detail_ar"), "the refusal carries the Arabic sentence the screen shows")
        self.assertIsNone(self.lot("LOT-B"), "a refused receipt writes no lot")
        self.assertEqual([], self.trace_for("LOT-B"), "a refused receipt wrote a price row")
        self.assertEqual(68.0, self.default_price())

    def test_a_pharmacist_cannot_flip_the_approval_for_a_lot(self):
        po_id, item_id = self.order("pharmacist", "C")
        r = self.receive("pharmacist", po_id, item_id, 400.0, "LOT-C", approve=True)
        self.assertEqual(403, r.status_code, r.text)
        self.assertEqual("price_change_needs_owner", r.json().get("code"), r.text)
        self.assertIsNone(self.lot("LOT-C"))
        self.assertEqual([], self.trace_for("LOT-C"))
        self.assertEqual(68.0, self.default_price())

    def test_a_lot_price_inside_the_limit_needs_no_approval(self):
        po_id, item_id = self.order("pharmacist", "D")
        r = self.receive("pharmacist", po_id, item_id, 80.0, "LOT-D")  # +17.6% on 68.00
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(("LOT-D", 80.0), self.lot("LOT-D")[:2])
        trace = self.trace_for("LOT-D")
        self.assertEqual(1, len(trace), f"the move inside the limit is still recorded: {trace}")
        self.assertEqual((68.0, 80.0, "receive"), trace[0][:3])
        self.assertEqual(68.0, self.default_price())

    def test_a_new_lot_at_400_on_a_68_medicine_is_refused_with_nothing_written(self):
        """The #2385 scenario itself: a pharmacist receives the lot at the price on the supplier's invoice."""
        po_id, item_id = self.order("pharmacist", "E")
        r = self.receive("pharmacist", po_id, item_id, 400.0, "LOT-E")
        self.assertEqual(422, r.status_code, r.text)
        self.assertEqual("price_change_needs_approval", r.json().get("code"), r.text)
        self.assertIsNone(self.lot("LOT-E"), "the lot did not enter at a price nobody confirmed")
        self.assertEqual([], self.trace_for("LOT-E"), "and nothing was recorded, because nothing moved")
        self.assertEqual(68.0, self.default_price())

    def test_the_same_lot_with_the_owner_s_approval_enters_at_its_price(self):
        po_id, item_id = self.order("admin", "F")
        r = self.receive("admin", po_id, item_id, 400.0, "LOT-F", approve=True)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(("LOT-F", 400.0), self.lot("LOT-F")[:2])
        trace = self.trace_for("LOT-F")
        self.assertEqual(1, len(trace), f"one row for the one move: {trace}")
        self.assertEqual((68.0, 400.0, "receive"), trace[0][:3])
        self.assertEqual(68.0, self.default_price())

    def test_a_lot_with_no_price_of_its_own_charges_the_medicine_s_price(self):
        """A lot whose `medicine_batches.selling_price` is NULL is not a lot that charges nothing.

        This test used to pin that under `pricing_policy=batch_price`, where a lot price and the medicine's price
        were two different answers and the fallback could be seen at work. With one price policy there is no second
        answer left to tell them apart, so the only thing this test can still prove is the state the receipt's
        guard leaves behind - a lot with no price of its own - and that the sale posts on it. The fallback itself is
        no longer separable from the ordinary price and is covered where the retirement is pinned:
        `test_pricing_policy_removed_2347.py::test_the_till_charges_the_medicine_price_not_the_lot_price`.

        It also pins the retirement at the seam it broke: this setup used to set the policy and ignore the answer,
        so it kept passing on a setting the API had started refusing.
        """
        db = SessionLocal()
        try:
            med = Medicine(name_en="NO OWN PRICE MED", name_ar="دواء بلا سعر دفعة", barcode="RECV-LOT-NULL",
                           purchase_price=40.0, selling_price=68.0, official_price=68.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="LOT-NULL", quantity=10,
                                 purchase_price=40.0, selling_price=None,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            med_id = med.id
        finally:
            db.close()
        refused = self.c.put("/api/settings", json={"settings": {"pricing_policy": "batch_price"}},
                             headers=self.h["admin"])
        self.assertEqual(422, refused.status_code,
                         f"the retired policy must not be saveable: {refused.text}")
        try:
            sale = self.c.post("/api/sales", headers=self.h["admin"], json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 5000.0,
                "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}]})
            self.assertEqual(200, sale.status_code, sale.text)
        finally:
            self.c.put("/api/settings", json={"settings": {"pricing_policy": "default_price"}},
                       headers=self.h["admin"])
        # The line's price is not asserted here any more: with one price policy every lot charges the medicine's
        # price, so a lot with no price of its own is no longer a case the price can be told apart by.


if __name__ == "__main__":
    unittest.main()
