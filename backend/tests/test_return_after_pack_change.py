"""A return on an old invoice after the pharmacy corrected the medicine's pack size.

The invoice line records a quantity and a unit, and the money side of a return is computed from the tablets the
line stands for. That divisor was read live from the medicine, so correcting a pack size (a supplier changes the
pack, or the pharmacist fixes a wrong one) silently repriced every earlier invoice: the customer who bought a box
of three strips for 30.00 and hands one strip back must get 10.00, not a share of the new pack size.

Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_packchange_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pack.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnAfterPackChange(unittest.TestCase):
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

    def _med(self, name, price, strips, tabs_per_strip):
        db = SessionLocal()
        try:
            med = Medicine(name_en=name, name_ar=name, barcode=name, purchase_price=5, selling_price=price,
                           min_stock=0, strips_per_box=strips, tablets_per_strip=tabs_per_strip)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"{name}-B", quantity=20,
                                 purchase_price=5, selling_price=price,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            return med.id
        finally:
            db.close()

    def _repackage(self, med_id, strips, tabs_per_strip):
        db = SessionLocal()
        try:
            med = db.get(Medicine, med_id)
            med.strips_per_box = strips
            med.tablets_per_strip = tabs_per_strip
            db.commit()
        finally:
            db.close()

    def _sell_box(self, med_id):
        r = self.c.post("/api/sales", headers=self.h,
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                              "items": [{"medicine_id": med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_strip_returned_after_the_pack_size_changed_is_paid_at_the_price_it_was_sold_at(self):
        """One box of three strips, 30.00. The pack is later corrected to five strips. One strip back = 10.00."""
        med_id = self._med("PACK-A", 30, 3, 10)
        sale = self._sell_box(med_id)
        line = sale["items"][0]
        self.assertEqual(float(line["line_total"]), 30.0)

        self._repackage(med_id, 5, 10)  # the pack size the pharmacy now stocks

        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1, "unit": "strip"}],
                              "reason": "customer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(r.json()["refund_amount"]), 10.00,
                         "one of the three strips that were sold is a third of the 30.00 box, "
                         "whatever the pack size is today")

    def test_the_whole_box_can_still_come_back_after_the_pack_size_changed(self):
        """Thirty tablets came out of that box; after the pack is corrected to fifty, all thirty must still return."""
        med_id = self._med("PACK-B", 30, 3, 10)
        sale = self._sell_box(med_id)
        line = sale["items"][0]

        self._repackage(med_id, 5, 10)

        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 30, "unit": "tablet"}],
                              "reason": "customer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(r.json()["refund_amount"]), 30.00, "the whole box back is the whole 30.00")


    def test_a_smaller_pack_correction_still_closes_the_invoice(self):
        """One box of five strips, 50.00, later corrected to three strips. The whole box back must refund 50.00
        and close the invoice: the line was fifty tablets, not thirty."""
        med_id = self._med("PACK-C", 50, 5, 10)
        sale = self._sell_box(med_id)
        line = sale["items"][0]
        self.assertEqual(float(line["line_total"]), 50.0)

        self._repackage(med_id, 3, 10)  # corrected downwards

        # the customer hands back what is left of the box, in tablets
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 50, "unit": "tablet"}],
                              "reason": "customer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(r.json()["refund_amount"]), 50.00,
                         "the box that was sold held fifty tablets, so all fifty back is the whole 50.00")
        db = SessionLocal()
        try:
            from app.models import Sale
            refreshed = db.get(Sale, sale["id"])
            self.assertEqual(refreshed.status, "refunded", "the invoice is fully back and must say so")
        finally:
            db.close()

    def test_a_line_sold_before_the_pack_was_recorded_falls_back_to_the_medicine(self):
        """Rows written before 0066 carry 0, which means "not recorded": they behave exactly as they did before."""
        med_id = self._med("PACK-D", 30, 3, 10)
        sale = self._sell_box(med_id)
        line = sale["items"][0]
        db = SessionLocal()
        try:
            from app.models import SaleItem
            row = db.get(SaleItem, line["id"])
            row.tablets_per_box = 0
            row.tablets_per_strip = 0
            db.commit()
        finally:
            db.close()

        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1, "unit": "strip"}],
                              "reason": "customer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(r.json()["refund_amount"]), 10.00, "one of three strips of a 30.00 box")

    def _batch_tablets(self, med_id, today_pack):
        """What the shelf holds for the lot the sale came from, counted in tablets at today's pack.

        Stock is kept as whole boxes plus loose tablets and read back through the medicine's current pack, so the
        number that has to balance is the tablet count, not the box count."""
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med_id).one()
            return int(b.quantity or 0) * today_pack + int(b.loose_units or 0)
        finally:
            db.close()

    def test_a_box_returned_after_the_pack_grew_puts_back_only_the_tablets_that_left(self):
        """One box of a one-tablet pack: one tablet left the shelf. Corrected to two strips of twelve, that same
        box back is still one tablet - not a whole 24-tablet box of stock the pharmacy never had."""
        med_id = self._med("PACK-E", 46, 1, 1)
        sale = self._sell_box(med_id)
        line = sale["items"][0]
        self.assertEqual(float(line["line_total"]), 46.0)
        self.assertEqual(self._batch_tablets(med_id, 1), 19, "one box of one tablet sold")

        self._repackage(med_id, 2, 12)  # today's pack: twenty-four tablets a box

        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1, "unit": "box"}],
                              "reason": "customer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._batch_tablets(med_id, 24), 19 * 24 + 1,
                         "one tablet left the shelf, so exactly one comes back")

    def test_a_box_returned_after_the_pack_shrank_puts_back_every_tablet(self):
        """One box of twenty-four, later corrected to twelve a box: the box that comes back is twenty-four tablets,
        which is two of today's boxes - not one."""
        med_id = self._med("PACK-F", 48, 2, 12)
        sale = self._sell_box(med_id)
        line = sale["items"][0]
        self._repackage(med_id, 1, 12)  # today's pack: twelve tablets a box

        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1, "unit": "box"}],
                              "reason": "customer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._batch_tablets(med_id, 12), 19 * 12 + 24,
                         "the box that was sold held twenty-four tablets, so all twenty-four come back")


if __name__ == "__main__":
    unittest.main()
