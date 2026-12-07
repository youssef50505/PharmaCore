"""A threshold the program invents (#1868).

min_stock defaulted to 15 in four places: the create schema, the ORM column, the import mapping and the import
planner. A medicine whose owner never set a threshold was then measured against 15 in the low-stock list, and the
reorder list added a floor of 10 units on top of it. Zero is a real answer - "tell me when the shelf is empty" - so
every default is zero now, and nothing suggests ordering units nobody asked for.
"""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class MinStockDefaultZeroTests(_Base):
    locals().update(_INHERITED)

    def make(self, barcode, stock, min_stock=None):
        db = SessionLocal()
        try:
            extra = {} if min_stock is None else {"min_stock": min_stock}
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=15, strips_per_box=1, tablets_per_strip=1, **extra)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number="M1",
                                 expiry_date=clock.today() + timedelta(days=300), quantity=stock,
                                 initial_quantity=max(stock, 1), purchase_price=10, selling_price=15, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def test_the_column_has_no_invented_threshold(self):
        mid = self.make("MS-DEFAULT", stock=0)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Medicine).filter(Medicine.id == mid).first().min_stock, 0)
        finally:
            db.close()

    def test_a_medicine_created_without_a_threshold_stores_zero(self):
        r = self.call("admin", "POST", "/api/medicines",
                      {"name_en": "MS-API", "name_ar": "دواء", "barcode": "MS-API-1868",
                       "purchase_price": 10, "selling_price": 15})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["min_stock"], 0)

    def test_a_medicine_with_no_threshold_and_no_sales_suggests_no_order(self):
        mid = self.make("MS-NOSALE", stock=0, min_stock=0)
        r = self.call("admin", "GET", "/api/inventory/overview")
        self.assertEqual(r.status_code, 200, r.text)
        s = next((x for x in r.json()["reorder_suggestions"] if x["medicine_id"] == mid), None)
        self.assertIsNotNone(s, "a medicine at zero stock with no threshold is still listed")
        # the old floor of 10 units invented an order for a shelf that simply ran out
        self.assertEqual(s["suggested_order_qty"], 0)
