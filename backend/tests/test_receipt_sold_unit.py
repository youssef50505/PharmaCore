"""The sale line keeps the unit the cashier rang, and the receipt prints it.

A strip sale used to be stored as 12 tablets at 1.52, so the slip read `12 tablets | 1.52 | 18.25` - it did not
multiply out (12 x 1.52 = 18.24) and it never said the customer bought one strip. The line now records the unit that
was rung, the quantity in that unit and the price per that unit; the receipt prints them, and a line sold before this
was recorded falls back to what it printed before rather than failing.
main agent decision 16:34 (#1497, second defect).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_soldunit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'soldunit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, SaleReturn  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import _return_receipt_rows, _sale_receipt_rows  # noqa: E402


class SoldUnitOnTheReceipt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # 2 strips of 12 tablets in a box at 36.50: one strip is 18.25
            # a medicine, so exempt: the figures below are the shelf price of a strip, and a shop-rate line would
            # print that price with VAT added on top of it, which is a different number and a different question
            med = Medicine(name_en="Panadol", name_ar="بانادول", barcode="SOLD-UNIT-1",
                           strips_per_box=2, tablets_per_strip=12, purchase_price=25, selling_price=36.50,
                           tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SU-1", quantity=5, loose_units=0,
                                 purchase_price=25, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.med_id = med.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 200}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, unit, quantity):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": unit}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def line(self, sale_id):
        with SessionLocal() as db:
            return db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one()

    def row(self, sale_id):
        with SessionLocal() as db:
            sale = db.query(Sale).filter(Sale.id == sale_id).one()
            rows = _sale_receipt_rows(sale)
        return next(r for r in rows if r[0].startswith("Panadol"))

    def test_one_strip_is_recorded_as_one_strip_and_prints_as_one(self):
        sale_id = self.sell("strip", 1)
        line = self.line(sale_id)
        self.assertEqual(line.sold_unit, "strip")
        self.assertEqual(line.sold_quantity, 1)
        self.assertEqual(Decimal(str(line.sold_unit_price)).quantize(Decimal("0.01")), Decimal("18.25"))
        # the stock basis is untouched: the line is still 12 tablets for stock and returns
        self.assertEqual((line.unit, line.quantity), ("tablet", 12))

        row = self.row(sale_id)
        self.assertEqual(row[2], "1 strip (12 tablets)")
        self.assertEqual(row[3], "18.25")
        self.assertEqual(row[4], "18.25")
        # it multiplies out: the printed unit price times the printed quantity is the printed line total
        self.assertEqual(Decimal(row[3]) * Decimal(str(line.sold_quantity)), Decimal(row[4]))

    def test_the_sale_json_carries_the_sold_unit_for_the_receipt_on_screen(self):
        """The printed PDF is not the only receipt: the till draws its own from the sale it gets back, and that one
        printed 12 tablets at 1.52 too. The sold unit has to reach it."""
        sale_id = self.sell("strip", 1)
        r = self.c.get("/api/sales?branch_id=1&limit=5", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        sale = next(s for s in r.json() if s["id"] == sale_id)
        item = sale["items"][0]
        self.assertEqual(item["sold_unit"], "strip")
        self.assertEqual(float(item["sold_quantity"]), 1.0)
        self.assertEqual(Decimal(str(item["sold_unit_price"])).quantize(Decimal("0.01")), Decimal("18.25"))
        # the tablet basis is still what stock and returns read
        self.assertEqual((item["unit"], item["quantity"]), ("tablet", 12))

    def test_a_box_sale_still_prints_as_a_box_and_multiplies_out(self):
        sale_id = self.sell("box", 1)
        line = self.line(sale_id)
        self.assertEqual((line.sold_unit, line.sold_quantity), ("box", 1))
        row = self.row(sale_id)
        self.assertEqual(row[2], "1 box")
        self.assertEqual((row[3], row[4]), ("36.50", "36.50"))

    def return_one(self, sale_id, sale_item_id, unit, quantity):
        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale_item_id, "quantity": quantity, "unit": unit}]})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            ret = db.query(SaleReturn).filter(SaleReturn.id == r.json()["id"]).one()
            return _return_receipt_rows(ret)[0]

    def test_a_strip_returned_from_a_strip_sale_prints_the_strips_own_price(self):
        """The row used to copy the sale line's stored price, which is the tablet's: "strip | 1 | 1.52 | 18.25"."""
        sale_id = self.sell("strip", 1)
        with SessionLocal() as db:
            item_id = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one().id
        row = self.return_one(sale_id, item_id, "strip", 1)
        self.assertEqual(row[2], "strip")
        self.assertEqual((row[3], row[4], row[5]), ("1", "18.25", "18.25"))

    def test_a_strip_returned_from_a_box_sale_prints_the_strips_own_price(self):
        """A box line's stored price is the box's: the row used to print "strip | 1 | 36.50 | 18.25"."""
        sale_id = self.sell("box", 1)
        with SessionLocal() as db:
            item_id = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one().id
        row = self.return_one(sale_id, item_id, "strip", 1)
        self.assertEqual((row[2], row[3], row[4], row[5]), ("strip", "1", "18.25", "18.25"))

    def test_every_return_row_multiplies_out_to_its_own_amount(self):
        """The rule for a printed slip: price x quantity = amount, on a box, a strip and a tablet return alike."""
        sale_id = self.sell("box", 1)
        with SessionLocal() as db:
            item_id = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one().id
        for unit, qty in (("strip", 1), ("tablet", 3)):
            row = self.return_one(sale_id, item_id, unit, qty)
            printed = Decimal(row[4]) * Decimal(row[3])
            self.assertEqual(printed.quantize(Decimal("0.01")), Decimal(row[5]),
                             f"{unit} row does not multiply out: {row}")

    def test_a_line_sold_before_the_unit_was_recorded_prints_as_it_did(self):
        sale_id = self.sell("strip", 1)
        with SessionLocal() as db:
            line = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one()
            line.sold_unit = None
            line.sold_quantity = None
            line.sold_unit_price = None
            db.commit()
        row = self.row(sale_id)
        self.assertEqual(row[2], "12 tablets")   # the old behaviour, not a crash
        self.assertEqual(row[3], "1.52")

    def test_a_fractional_unit_price_prints_at_the_precision_that_multiplies_out(self):
        """INV-2026-1064: a tablet at 1.9167, twelve of them, an amount of 23.00.

        Printed at two decimals the row read 1.92 x 12 = 23.04 against a printed 23.00, with no discount line to
        bridge the four piastres. The stored figures are the reported ones; only the printed price may change."""
        sale_id = self.sell("tablet", 12)
        with SessionLocal() as db:
            line = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one()
            line.sold_unit, line.sold_quantity, line.sold_unit_price = "tablet", 12, 1.9167
            line.unit_price, line.line_total = 1.9167, 23.00
            db.commit()
        row = self.row(sale_id)
        printed_price, printed_amount = Decimal(row[3]), Decimal(row[4])
        self.assertEqual((printed_price * Decimal(12)).quantize(Decimal("0.01")), printed_amount,
                         f"the printed row does not multiply out: {row}")
        self.assertEqual(printed_price, Decimal("1.9167"), f"the row still prints the rounded price: {row}")

    def add_batch(self, number, quantity):
        with SessionLocal() as db:
            db.add(MedicineBatch(medicine_id=self.med_id, branch_id=1, batch_number=number, quantity=quantity,
                                 loose_units=0, purchase_price=25, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=400)))
            db.commit()

    def test_a_return_across_two_batches_prints_each_batch(self):
        """Two lines of the same medicine at the same price are only distinguishable on the voucher by their batch."""
        self.add_batch("SU-2", 5)
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": 7, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale_id = r.json()["id"]
        with SessionLocal() as db:
            items = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).order_by(SaleItem.id).all()
            wanted = [{"sale_item_id": it.id, "quantity": it.quantity, "unit": "box"} for it in items]
        self.assertGreaterEqual(len(wanted), 2, "the sale did not split across the two batches")
        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={"items": wanted})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            ret = db.query(SaleReturn).filter(SaleReturn.id == r.json()["id"]).one()
            rows = _return_receipt_rows(ret)[:len(wanted)]
        batches = [row[1] for row in rows]
        self.assertEqual(len(batches), 2, rows)
        self.assertTrue(all(batches), f"a return line prints no batch: {rows}")
        self.assertEqual(len(set(batches)), 2, f"two return lines print the same batch: {rows}")


if __name__ == "__main__":
    unittest.main()
