"""A customer who bought a whole box and hands back two strips.

The invoice line was sold in boxes, so the refund, the allowance check and the stock put-back all have to be
counted in tablets: the customer gets back the share of what they actually paid for those strips, and the
batch gets loose tablets, never a whole box with tablets missing. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_partialreturn_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'partial.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

STRIPS = 3         # strips per box
STRIP_TABS = 10    # tablets per strip
TPB = STRIPS * STRIP_TABS


class ReturnPartialUnit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="PART-ONE", name_ar="PART-ONE", barcode="PART-ONE",
                           purchase_price=5, selling_price=30, min_stock=0,
                           strips_per_box=STRIPS, tablets_per_strip=STRIP_TABS)
            other = Medicine(name_en="PART-TWO", name_ar="PART-TWO", barcode="PART-TWO",
                             purchase_price=5, selling_price=70, min_stock=0,
                             strips_per_box=STRIPS, tablets_per_strip=STRIP_TABS)
            db.add_all([med, other])
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PART-B1", quantity=200,
                                  purchase_price=5, selling_price=30,
                                  expiry_date=clock.today() + timedelta(days=300), status="active")
            obatch = MedicineBatch(medicine_id=other.id, branch_id=1, batch_number="PART-B2", quantity=50,
                                   purchase_price=5, selling_price=70,
                                   expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add_all([batch, obatch])
            db.commit()
            cls.med_id, cls.other_id = med.id, other.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers -------------------------------------------------------------------------------------------------
    def _classify(self, med_id, treatment):
        """This test's own VAT classification: the fixture decides it, not the catalogue default."""
        db = SessionLocal()
        try:
            med = db.get(Medicine, med_id)
            med.tax_treatment = treatment
            med.tax_reason_code = "shop_default" if treatment == "shop" else "vat_exempt_medicine"
            db.commit()
        finally:
            db.close()

    def _rate(self, value):
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"tax_rate": str(value)}})
        self.assertEqual(r.status_code, 200, r.text)

    def _sell(self, items, **kw):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "items": items}
        body.update(kw)
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _new_med(self, name, price, boxes):
        """Its own medicine and batch per test, so stock assertions never depend on the order tests ran in."""
        db = SessionLocal()
        try:
            med = Medicine(name_en=name, name_ar=name, barcode=name, purchase_price=5, selling_price=price,
                           min_stock=0, strips_per_box=STRIPS, tablets_per_strip=STRIP_TABS)
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"{name}-B", quantity=boxes,
                                  purchase_price=5, selling_price=price,
                                  expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(batch)
            db.commit()
            return med.id, batch.id
        finally:
            db.close()

    def _batch(self, batch_id):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            db.refresh(b)
            return b.quantity, b.loose_units or 0
        finally:
            db.close()

    def _return(self, sale_id, lines, reason="customer"):
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                           json={"items": lines, "reason": reason})

    # -- the five cases ------------------------------------------------------------------------------------------
    def test_a_box_bought_and_two_strips_returned_is_allowed_and_paid_by_the_tablet(self):
        """The invoice line is one box; two strips come back. The refund is the strips' share of that box."""
        med_id, _batch_id = self._new_med("PART-A", 30, 10)
        sale = self._sell([{"medicine_id": med_id, "unit": "box", "quantity": 1}])
        line = sale["items"][0]
        self.assertEqual(float(line["line_total"]), 30.0)
        r = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 2, "unit": "strip"}])
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(float(body["refund_amount"]), 20.00,
                         "two of three strips is two thirds of the 30.00 box")
        self.assertEqual(body["items"][0]["unit"], "strip")
        self.assertEqual(body["items"][0]["quantity"], 2)

    def test_the_refund_on_a_discounted_taxed_line_is_the_piaster_share(self):
        """A 10.00 invoice discount and 14% tax on a 100.00 basket: the 30.00 line is 30.78 of the 102.60 paid,
        and two of its three strips are 20.52 back, not the undiscounted 20.00 and not 20.53."""
        med_id, _batch_id = self._new_med("PART-B", 30, 10)
        # This is the one test here that measures VAT, so it says so: both lines taxable, the shop at 14, and the
        # other tests keep their exempt lines when this one is done.
        self._classify(med_id, "shop")
        self._classify(self.other_id, "shop")
        self.addCleanup(self._classify, med_id, "exempt")
        self.addCleanup(self._classify, self.other_id, "exempt")
        self._rate(14)
        sale = self._sell([
            {"medicine_id": med_id, "unit": "box", "quantity": 1},
            {"medicine_id": self.other_id, "unit": "box", "quantity": 1},
        ], discount_amount=10.0, tax_rate=14.0)
        self.assertEqual(float(sale["total_amount"]), 102.60, sale)
        line = [i for i in sale["items"] if i["medicine_id"] == med_id][0]
        self.assertEqual(float(line["line_total"]), 30.0)
        r = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 2, "unit": "strip"}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(r.json()["refund_amount"]), 20.52,
                         "the strips carry their share of the discount and the tax")

        # and the rest of the box still gives back exactly the rest of the line: 30.78 - 20.52
        r2 = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 1, "unit": "strip"}])
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(float(r2.json()["refund_amount"]), 10.26,
                         "the last strip takes the rounding rest, so the line totals 30.78")

    def test_stock_goes_back_as_loose_tablets_in_the_same_batch_never_a_whole_box(self):
        med_id, batch_id = self._new_med("PART-C", 30, 10)
        before_qty, before_loose = self._batch(batch_id)
        sale = self._sell([{"medicine_id": med_id, "unit": "box", "quantity": 2}])
        line = sale["items"][0]
        after_sale = self._batch(batch_id)
        self.assertEqual(after_sale[0], before_qty - 2, "two boxes left the shelf")

        r = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 2, "unit": "strip"}])
        self.assertEqual(r.status_code, 200, r.text)
        qty, loose = self._batch(batch_id)
        self.assertEqual(qty * TPB + loose, after_sale[0] * TPB + after_sale[1] + 2 * STRIP_TABS,
                         "exactly the two strips came back, as tablets")
        self.assertEqual((qty, loose), (after_sale[0], after_sale[1] + 2 * STRIP_TABS),
                         "the two strips are loose tablets in the same batch, not a whole box")
        self.assertLess(loose, TPB, "and nothing was rounded up into a box")

        db = SessionLocal()
        try:
            mv = (db.query(StockMovement)
                  .filter(StockMovement.reference_type == "RETURN",
                          StockMovement.reference_id == r.json()["id"])
                  .all())
            self.assertEqual(len(mv), 1)
            self.assertEqual(mv[0].batch_id, batch_id, "the refund movement names the batch that received it")
            self.assertEqual(mv[0].quantity_change, 2 * STRIP_TABS, "the movement is the tablets that came back")
        finally:
            db.close()

    def test_returning_more_tablets_than_the_line_allows_is_refused_with_the_allowance_message(self):
        med_id, _batch_id = self._new_med("PART-D", 30, 10)
        sale = self._sell([{"medicine_id": med_id, "unit": "box", "quantity": 1}])
        line = sale["items"][0]
        r = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 4, "unit": "strip"}])
        self.assertEqual(r.status_code, 400, r.text)
        detail = r.json()["detail"]
        message = detail if isinstance(detail, str) else detail.get("message", "")
        self.assertIn("Cannot return 40 tablets of PART-D: only 30 left to return.", message)

        # two strips first, then the remaining strip is fine and the fourth is not
        self.assertEqual(self._return(sale["id"], [
            {"sale_item_id": line["id"], "quantity": 2, "unit": "strip"}]).status_code, 200)
        r2 = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 4, "unit": "strip"}])
        self.assertEqual(r2.status_code, 400, r2.text)
        detail2 = r2.json()["detail"]
        message2 = detail2 if isinstance(detail2, str) else detail2.get("message", "")
        self.assertIn("only 10 left to return.", message2,
                      "the two strips already returned are counted in tablets, not as boxes")

    def test_a_whole_unit_return_is_unchanged(self):
        """The path that exists today: a box line comes back as a box, the batch gains a box."""
        med_id, batch_id = self._new_med("PART-E", 30, 10)
        sale = self._sell([{"medicine_id": med_id, "unit": "box", "quantity": 2}])
        line = sale["items"][0]
        before = self._batch(batch_id)
        r = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 1}])
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(float(body["refund_amount"]), 30.00)
        self.assertEqual(body["items"][0]["unit"], "box", "no unit sent means the line's own unit")
        self.assertEqual(body["items"][0]["quantity"], 1)
        qty, loose = self._batch(batch_id)
        self.assertEqual(qty, before[0] + 1, "the box went back as a box")
        self.assertEqual(loose, before[1])

        # and the second box still comes back: 2 - 1 = 1 left in the line's own unit
        r2 = self._return(sale["id"], [{"sale_item_id": line["id"], "quantity": 1, "unit": "box"}])
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(float(r2.json()["refund_amount"]), 30.00)
        sale_after = self.c.get(f"/api/sales/{sale['id']}", headers=self.h)
        if sale_after.status_code == 200:
            self.assertEqual(sale_after.json()["status"], "refunded", "everything came back, so the invoice is refunded")


if __name__ == "__main__":
    unittest.main()
