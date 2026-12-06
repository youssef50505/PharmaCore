"""A returned strip has one price, and the books use it: refund, ledger cost and the report must agree.

Two changes met here. The refund is priced on the pack the sale line was sold under (the line's snapshot), and the
ledger's COGS credit and the product-movement report's refund cost price a returned unit as its share of the box.
If the catalogue moves after the sale - the price, or the pack size - all three must still read the line's own
numbers, or the shop refunds one figure and books another.

Scenario: a box of 30 sold at 10.00, catalogue edited to 6.00, one strip of 10 handed back. The customer gets a
third of the box (3.33), the books take a third of the box cost off (1.67), the report says the same 1.67, and the
units sold drop by the 10 tablets that came back.

Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_packcost_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'packcost.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem  # noqa: E402
from app.modules.analytics.reports_schemas import _Scope  # noqa: E402
from app.modules.analytics.reports_service import _refund_adjustments, medicine_rows  # noqa: E402
from app.modules.finance.accounting import _return_effects  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BOX_PRICE = 10.00
BOX_COST = 5.00
STRIPS = 3
STRIP_TABS = 10


class ReturnPackAndCostAgree(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _med(self, name):
        db = SessionLocal()
        try:
            med = Medicine(name_en=name, name_ar=name, barcode=name, purchase_price=BOX_COST,
                           selling_price=BOX_PRICE, min_stock=0, strips_per_box=STRIPS,
                           tablets_per_strip=STRIP_TABS)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"{name}-B", quantity=20,
                                 purchase_price=BOX_COST, selling_price=BOX_PRICE,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            return med.id
        finally:
            db.close()

    def _sell_one_box(self, med_id):
        r = self.c.post("/api/sales", headers=self.h,
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                              "items": [{"medicine_id": med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _edit(self, med_id, **fields):
        r = self.c.put(f"/api/medicines/{med_id}", headers=self.h, json=fields)
        self.assertEqual(r.status_code, 200, r.text)

    def _set_pack_in_db(self, med_id, strips_per_box, tablets_per_strip):
        """A pack that differs from the one the shelf was received in.

        The API refuses a pack change while stock is held (#1477), and these cases sell a box before correcting the
        pack - the state a shop reaches from stock received before the rule, or from the importer. The snapshot rule
        has to hold for that stock either way, so the fixture writes the columns the way that state exists.
        """
        db = SessionLocal()
        try:
            db.query(Medicine).filter(Medicine.id == med_id).update(
                {"strips_per_box": strips_per_box, "tablets_per_strip": tablets_per_strip})
            db.commit()
        finally:
            db.close()

    def _return(self, sale_id, line_id, qty, unit):
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                           json={"items": [{"sale_item_id": line_id, "quantity": qty, "unit": unit}],
                                 "reason": "customer"})

    def _window(self):
        return clock.now() - timedelta(days=1), clock.now() + timedelta(days=1)

    def _ledger_return_cost(self):
        lo, hi = self._window()
        db = SessionLocal()
        try:
            return sum((row["cost"] for row in _return_effects(db, lo, hi, None)), 0)
        finally:
            db.close()

    def _report_return_cost(self, med_id):
        lo, hi = self._window()
        db = SessionLocal()
        try:
            rows = [r for r in _refund_adjustments(db, _Scope(None, lo, hi)) if r["medicine_id"] == med_id]
            return sum((r["cost"] for r in rows), 0)
        finally:
            db.close()

    def _units_sold(self, med_id):
        lo, hi = self._window()
        db = SessionLocal()
        try:
            for row in medicine_rows(db, _Scope(None, lo, hi)):
                if row["medicine_id"] == med_id:
                    return row["units_sold"]
            return 0
        finally:
            db.close()

    def test_the_price_edit_moves_nothing_on_a_returned_strip(self):
        """Main's scenario: 10.00 box of 30, catalogue to 6.00, one strip of 10 back."""
        med_id = self._med("AGREE-PRICE")
        sale = self._sell_one_box(med_id)
        line_id = sale["items"][0]["id"]
        self._edit(med_id, selling_price=6.00, purchase_price=6.00)
        sold_before = self._units_sold(med_id)
        ledger_before = self._ledger_return_cost()

        r = self._return(sale["id"], line_id, 10, "tablet")
        self.assertEqual(r.status_code, 200, r.text)

        self.assertAlmostEqual(float(r.json()["refund_amount"]), 3.33, places=2,
                               msg="a strip of 10 out of the 30 sold is a third of 10.00")
        ledger = float(self._ledger_return_cost() - ledger_before)
        report = float(self._report_return_cost(med_id))
        self.assertAlmostEqual(ledger, 1.67, places=2,
                               msg=f"the ledger must credit a third of the 5.00 box cost, got {ledger}")
        self.assertAlmostEqual(report, ledger, places=2,
                               msg=f"the report's refund cost {report} must equal the ledger's {ledger}")
        self.assertEqual(self._units_sold(med_id), sold_before - 10,
                         msg="10 tablets came back, so 10 fewer units sold")

    def test_a_pack_correction_moves_nothing_on_a_returned_strip(self):
        """Same sale, but the pack is corrected 30 -> 20 after it. The books still owe a third of the box."""
        med_id = self._med("AGREE-PACK")
        sale = self._sell_one_box(med_id)
        line_id = sale["items"][0]["id"]
        self._set_pack_in_db(med_id, 2, 10)  # 20 tablets a box now
        ledger_before = self._ledger_return_cost()

        r = self._return(sale["id"], line_id, 10, "tablet")
        self.assertEqual(r.status_code, 200, r.text)

        self.assertAlmostEqual(float(r.json()["refund_amount"]), 3.33, places=2,
                               msg="the customer's third of a 30-tablet box does not change because the box shrank")
        ledger = float(self._ledger_return_cost() - ledger_before)
        report = float(self._report_return_cost(med_id))
        self.assertAlmostEqual(ledger, 1.67, places=2,
                               msg=f"the ledger must credit a third of the 5.00 box sold, got {ledger} (report says {report})")
        self.assertAlmostEqual(report, ledger, places=2,
                               msg=f"the report's refund cost {report} must equal the ledger's {ledger}")
    def test_a_line_from_before_the_pack_columns_still_credits_a_share(self):
        """An old database: the line records no pack (0/0), so the medicine's pack is the only answer it leaves.

        The fallback must keep working, because every invoice written before migration 0066 has zeros there."""
        med_id = self._med("AGREE-OLD")
        sale = self._sell_one_box(med_id)
        line_id = sale["items"][0]["id"]
        db = SessionLocal()
        try:
            line = db.query(SaleItem).filter(SaleItem.id == line_id).one()
            line.tablets_per_box = 0
            line.tablets_per_strip = 0
            db.commit()
        finally:
            db.close()
        ledger_before = self._ledger_return_cost()

        r = self._return(sale["id"], line_id, 10, "tablet")
        self.assertEqual(r.status_code, 200, r.text)

        self.assertAlmostEqual(float(r.json()["refund_amount"]), 3.33, places=2,
                               msg="an old line still refunds its share of the 30.00 box through the medicine")
        ledger = float(self._ledger_return_cost() - ledger_before)
        report = float(self._report_return_cost(med_id))
        self.assertAlmostEqual(ledger, 1.67, places=2,
                               msg=f"an old line falls back to the medicine's pack: a third of 5.00, got {ledger}")
        self.assertAlmostEqual(report, ledger, places=2,
                               msg=f"the report's refund cost {report} must equal the ledger's {ledger}")
    def test_a_strip_returned_after_a_pack_correction_takes_its_own_ten_tablets_off_the_units_sold(self):
        """The units sold drop by the strip the customer handed back, not by today's strip.

        A box of three strips of ten (30 tablets) is later corrected to two strips of eight (16 tablets). The
        strip that comes back is the one that was sold: ten tablets, so the report's units sold must drop by ten."""
        med_id = self._med("AGREE-UNITS")
        sale = self._sell_one_box(med_id)
        line_id = sale["items"][0]["id"]
        self._set_pack_in_db(med_id, 2, 8)
        sold_before = self._units_sold(med_id)

        r = self._return(sale["id"], line_id, 1, "strip")
        self.assertEqual(r.status_code, 200, r.text)

        self.assertAlmostEqual(float(r.json()["refund_amount"]), 3.33, places=2)
        drop = sold_before - self._units_sold(med_id)
        self.assertEqual(drop, 10, msg=f"the strip sold held ten tablets, so units sold drop by 10, not {drop}")
