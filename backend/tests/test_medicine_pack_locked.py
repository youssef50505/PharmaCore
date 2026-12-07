"""A medicine's pack size cannot be re-cut while it holds stock (#1477).

The shelf is counted in the medicine's pack as it is today while every ledger row keeps the pack it was written with,
so changing `strips_per_box` / `tablets_per_strip` under stock moves the shrinkage line for stock nobody sold. The
edit form refuses it; the catalog importer leaves the pack alone and says so in the preview.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_packlock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'packlock.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch  # noqa: E402
from app.modules.catalog.importing.matching import MedSnap  # noqa: E402
from app.modules.catalog.importing.planner import plan_catalog  # noqa: E402
from app.modules.catalog.importing.readers import RawRow  # noqa: E402
from app.modules.catalog.importing.schema import ImportOptions  # noqa: E402
from app.modules.catalog.importing.validation import validate_row  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402


class PackLockedByStockApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _create(self, barcode, boxes, strips=3, tablets=10):
        payload = {"name_en": barcode, "name_ar": "دواء", "barcode": barcode, "category": "General",
                   "dosage_form": "Tablet", "purchase_price": 45, "selling_price": 60, "min_stock": 1,
                   "strips_per_box": strips, "tablets_per_strip": tablets, "branch_id": self.branch_id,
                   "initial_quantity": boxes, "batch_number": "QC-PACK-1",
                   "expiry_date": (clock.today() + timedelta(days=300)).isoformat()}
        r = self.c.post("/api/medicines", json=payload, headers=self.h)
        self.assertEqual(r.status_code in (200, 201), True, r.text)
        return r.json()["id"]

    def test_the_pack_is_refused_while_the_shelf_holds_stock(self):
        mid = self._create("QC-PACK-A", boxes=2)
        r = self.c.put(f"/api/medicines/{mid}", headers=self.h, json={"strips_per_box": 2})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("medicine_pack_locked", r.text)

    def test_the_pack_goes_through_on_an_empty_shelf(self):
        mid = self._create("QC-PACK-B", boxes=0)
        r = self.c.put(f"/api/medicines/{mid}", headers=self.h, json={"strips_per_box": 2})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["strips_per_box"], 2)

    def test_other_fields_still_edit_while_stock_is_held(self):
        mid = self._create("QC-PACK-C", boxes=2)
        r = self.c.put(f"/api/medicines/{mid}", headers=self.h, json={"name_en": "QC-PACK-C renamed"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name_en"], "QC-PACK-C renamed")

    def test_sending_the_same_pack_back_is_not_a_change(self):
        mid = self._create("QC-PACK-D", boxes=2)
        r = self.c.put(f"/api/medicines/{mid}", headers=self.h,
                       json={"strips_per_box": 3, "tablets_per_strip": 10, "min_stock": 4})
        self.assertEqual(r.status_code, 200, r.text)


def _snap(medicine_id, holds_stock, strips=3, tablets=10):
    return MedSnap(id=medicine_id, name_en="Med", name_ar="دواء", barcode="QC-PLAN-1",
                   strips_per_box=strips, tablets_per_strip=tablets, holds_stock=holds_stock)


def _plan(snap):
    row = validate_row(RawRow(line=2, values={"barcode": "QC-PLAN-1", "name_en": "Med",
                                              "strips_per_box": "2", "tablets_per_strip": "10"}), "catalog")
    return plan_catalog([row], [snap], ImportOptions(overwrite=True))


class PackLockedByStockImporter(unittest.TestCase):
    def test_the_importer_leaves_the_pack_of_a_stocked_medicine_and_says_so(self):
        item = _plan(_snap(1, holds_stock=True)).items[0]
        self.assertNotIn("strips_per_box", item.changes)
        self.assertNotIn("tablets_per_strip", item.changes)
        self.assertTrue(any(i.code == "pack_kept_with_stock" for i in item.issues), item.issues)

    def test_the_importer_still_sets_the_pack_of_an_empty_medicine(self):
        item = _plan(_snap(1, holds_stock=False)).items[0]
        self.assertIn("strips_per_box", item.changes)
        self.assertEqual(item.changes["strips_per_box"], (3, 2))


if __name__ == "__main__":
    unittest.main()
