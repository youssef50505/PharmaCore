"""Every quantity the stock screens read travels with the unit it is counted in.

An opened box holds no whole boxes but still holds tablets, so a batch with `quantity = 0` and
`loose_units = 5` is five tablets of stock. Before this, the expirations rows carried only
`quantity` and the returnable-batch list only `quantity`, so the page the owner decides disposal
from read "Qty 0" for a batch holding five loose tablets. The rows now carry `unit` for the box
count and `loose_unit` for the loose tablets. Isolated DB.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_qtyunits_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'qu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class StockQuantityUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branch = db.query(Branch).first()
            supplier = Supplier(name_en="Units Co", name_ar="وحدات", phone="01000000000")
            db.add(supplier)
            db.flush()
            med = Medicine(name_en="Opened Box Med", name_ar="علبة مفتوحة", barcode="QBX1",
                           purchase_price=10, selling_price=20, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            # the opened box: nothing whole left, five loose tablets in it
            opened = MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number="OPEN-1",
                                   quantity=0, loose_units=5, initial_quantity=30, purchase_price=10,
                                   supplier_id=supplier.id, expiry_date=clock.today() + timedelta(days=10))
            # an intact box next to it, same supplier, so the return list has a row too
            whole = MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number="WHOLE-1",
                                  quantity=4, loose_units=0, initial_quantity=4, purchase_price=10,
                                  supplier_id=supplier.id, expiry_date=clock.today() + timedelta(days=20))
            db.add_all([opened, whole])
            db.commit()
            cls.opened_id = opened.id
            cls.supplier_id = supplier.id
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    def _whole_batch_id(self):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.batch_number == "WHOLE-1").one().id
        finally:
            db.close()

    def _expiry_row(self, batch_id):
        body = self.c.get("/api/expirations?limit=1000", headers=self.h["admin"]).json()
        for rows in body["buckets"].values():
            for row in rows:
                if row["id"] == batch_id:
                    return row
        self.fail(f"batch {batch_id} missing from the expirations listing")

    def test_opened_box_reports_its_loose_tablets_with_units(self):
        """The row that reads 0 boxes must also say how many tablets are left in the box."""
        row = self._expiry_row(self.opened_id)
        self.assertEqual(row["quantity"], 0)
        self.assertEqual(row["unit"], "box")
        self.assertEqual(row["loose_units"], 5)
        self.assertEqual(row["loose_unit"], "tablet")
        self.assertEqual(row["units_per_box"], 30)

    def test_intact_box_reports_boxes_and_no_loose_tablets(self):
        row = self._expiry_row(self._whole_batch_id())
        self.assertEqual((row["quantity"], row["unit"]), (4, "box"))
        self.assertEqual(row["loose_units"], 0)

    def test_returnable_batches_say_the_unit_is_boxes(self):
        """The supplier receive/return dialog reads quantity too, so it carries the unit as well."""
        rows = self.c.get(f"/api/suppliers/{self.supplier_id}/returnable-batches", headers=self.h["admin"]).json()
        self.assertTrue(rows, "expected the intact batch to be returnable")
        for row in rows:
            self.assertEqual(row["unit"], "box")
            self.assertIn("loose_units", row)
            self.assertEqual(row["loose_unit"], "tablet")


if __name__ == "__main__":
    unittest.main()
