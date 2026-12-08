"""A CSV row is a price writer like the form, and it answers to the same guard (#2383).

Measured on main before this change, as a pharmacist: a file with `selling_price = 320` on a medicine priced 68.00
previewed as `{update: 1}` with `issues: []`, applied with 200, and the medicine was 320.00 afterwards - no refusal,
no limit, and no row in `medicine_price_history`. The row carried no `official_price`, so the planner's price check
never ran and the executor wrote the price from the plain change list.

The guard is the only place a price may be decided, and the import reaches it the same way the form does.
"""
import io
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_importguard_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'importguard.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicinePriceHistory  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ImportPriceGoesThroughTheGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med_ids = {}
            for barcode, price in (("IMP-A", 68.0), ("IMP-B", 68.0), ("IMP-C", 68.0)):
                med = Medicine(name_en=f"IMPORT {barcode}", name_ar="دواء", barcode=barcode, purchase_price=40.0,
                               selling_price=price, official_price=price, min_stock=0)
                db.add(med)
                db.flush()
                cls.med_ids[barcode] = med.id
            db.commit()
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

    def file(self, barcode, selling):
        return f"barcode,name_en,selling_price\n{barcode},IMPORT {barcode},{selling}\n".encode()

    def preview(self, role, data, allow):
        return self.c.post("/api/catalog/import/catalog/preview", headers=self.h[role],
                           files={"file": ("prices.csv", io.BytesIO(data), "text/csv")},
                           data={"overwrite": "true", "allow_large_price_changes": "true" if allow else "false"})

    def apply(self, role, data, sha, allow):
        return self.c.post("/api/catalog/import/catalog/apply", headers=self.h[role],
                           files={"file": ("prices.csv", io.BytesIO(data), "text/csv")},
                           data={"expected_sha256": sha, "overwrite": "true",
                                 "allow_large_price_changes": "true" if allow else "false"})

    def stored(self, barcode):
        """Read the price from the database, not from the response."""
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.barcode == barcode).one()
            rows = (db.query(MedicinePriceHistory)
                    .filter(MedicinePriceHistory.medicine_id == med.id, MedicinePriceHistory.field == "selling_price")
                    .all())
            return float(med.selling_price), [(float(r.old_value), float(r.new_value), r.source) for r in rows]
        finally:
            db.close()

    def test_a_pharmacist_cannot_import_a_370_percent_selling_move(self):
        data = self.file("IMP-A", "320")
        preview = self.preview("pharmacist", data, allow=False).json()
        held = [i for i in preview["items"] if i["action"] == "held"]
        self.assertEqual(1, len(held), f"the +370% row was not held: {preview['items']}")
        self.assertEqual("large_price_change", held[0]["issues"][0]["code"])
        self.assertIn("selling 68", held[0]["held_price"])

        applied = self.apply("pharmacist", data, preview["file_sha256"], allow=False)
        self.assertEqual(409, applied.status_code, applied.text)
        price, trace = self.stored("IMP-A")
        self.assertEqual(68.0, price, "a held import row must not move the shelf price")
        self.assertEqual([], trace, f"a held row wrote a price-history row: {trace}")

    def test_the_owner_can_import_it_and_the_move_is_recorded(self):
        data = self.file("IMP-B", "320")
        preview = self.preview("admin", data, allow=True).json()
        applied = self.apply("admin", data, preview["file_sha256"], allow=True)
        self.assertEqual(200, applied.status_code, applied.text)
        price, trace = self.stored("IMP-B")
        self.assertEqual(320.0, price)
        self.assertEqual([(68.0, 320.0, "import")], trace, f"the move must be recorded with where it came from: {trace}")

    def test_a_pharmacist_cannot_approve_through_the_import(self):
        data = self.file("IMP-C", "320")
        preview = self.preview("pharmacist", data, allow=True).json()
        applied = self.apply("pharmacist", data, preview["file_sha256"], allow=True)
        self.assertEqual(403, applied.status_code, applied.text)
        self.assertEqual("price_change_needs_owner", applied.json().get("code"))
        price, trace = self.stored("IMP-C")
        self.assertEqual(68.0, price)
        self.assertEqual([], trace)


if __name__ == "__main__":
    unittest.main()
