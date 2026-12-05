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


if __name__ == "__main__":
    unittest.main()
