"""The quick medicines import must read the official price column, or refuse to pretend it did (#2349).

Measured before this test existed, on c280bf90: a medicine at official 100.00 and selling 100.00, a file carrying
only `official_price = 320`, posted to POST /api/medicines/import/csv, answered 200 with updated: 1, and the official
price stayed 100.00 with an empty price log. The owner uploaded a price list and the screen told them it worked.

The rules are not invented here: `app/modules/catalog/importing/prices.py` already holds them for the catalogue
import - a selling price that followed the official price keeps following it, one above the ceiling is capped, and
one below it is the pharmacy's own discount and is left alone. The quick import is the incomplete copy of that
function, so these tests pin the same three behaviours.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_qimport_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'qimport.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicinePriceHistory  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class QuickImportReadsTheOfficialPrice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}

    def a_medicine(self, official, selling):
        with SessionLocal() as db:
            med = db.query(Medicine).order_by(Medicine.id).first()
            med.official_price = Decimal(str(official))
            med.selling_price = float(selling)
            db.query(MedicinePriceHistory).filter(MedicinePriceHistory.medicine_id == med.id).delete()
            db.commit()
            return med.id, med.barcode

    def upload(self, body: str):
        return self.c.post("/api/medicines/import/csv",
                           files={"file": ("prices.csv", body.encode(), "text/csv")}, headers=self.h)

    def after(self, med_id):
        with SessionLocal() as db:
            med = db.query(Medicine).filter(Medicine.id == med_id).one()
            rows = db.query(MedicinePriceHistory).filter(MedicinePriceHistory.medicine_id == med_id).all()
            return med, [(r.field, r.old_value, r.new_value) for r in rows]

    def test_a_file_that_only_moves_the_official_price_moves_it(self):
        med_id, barcode = self.a_medicine("100.00", 100.00)
        r = self.upload(f"barcode,name_en,official_price\n{barcode},Test,320\n")
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(1, r.json()["updated"], r.text)
        med, history = self.after(med_id)
        self.assertEqual(Decimal("320.00"), Decimal(str(med.official_price)),
                         "the file said the official price is 320.00 and the import left it at 100.00")
        # the shelf price was following the official price, so it follows it to the new one
        self.assertEqual(Decimal("320.00"), Decimal(str(med.selling_price)))
        self.assertIn(("official_price", 100.0, 320.0), history,
                      f"the price log is empty for a price that moved: {history}")

    def test_a_selling_price_below_the_official_price_is_the_pharmacys_own_discount(self):
        med_id, barcode = self.a_medicine("100.00", 90.00)
        r = self.upload(f"barcode,name_en,official_price\n{barcode},Test,320\n")
        self.assertEqual(200, r.status_code, r.text)
        med, _ = self.after(med_id)
        self.assertEqual(Decimal("320.00"), Decimal(str(med.official_price)))
        self.assertEqual(Decimal("90.00"), Decimal(str(med.selling_price)),
                         "a discount below the official price is the pharmacy's choice and must not be touched")

    def test_a_shelf_price_the_file_puts_above_the_ceiling_comes_down_to_it(self):
        med_id, barcode = self.a_medicine("100.00", 100.00)
        r = self.upload(f"barcode,name_en,official_price,selling_price\n{barcode},Test,320,400\n")
        self.assertEqual(200, r.status_code, r.text)
        med, _ = self.after(med_id)
        self.assertEqual(Decimal("320.00"), Decimal(str(med.official_price)))
        self.assertEqual(Decimal("320.00"), Decimal(str(med.selling_price)),
                         "a selling price above the official ceiling must come down to it, not sit above it")
        capped = [w for w in (r.json().get("warnings") or []) if w.get("code") == "selling_above_official"]
        self.assertTrue(capped, f"the price was capped and the answer did not say so: {r.json().get('warnings')}")

    def test_a_column_the_import_does_not_read_is_named_in_the_answer(self):
        med_id, barcode = self.a_medicine("100.00", 100.00)
        r = self.upload(f"barcode,name_en,pharmacy_note\n{barcode},Test,hello\n")
        self.assertEqual(200, r.status_code, "an extra column must never fail the file")
        # The answer names it under the same key the catalogue importer has always used for this fact (#2349 landed
        # that half on main before this branch did, so the shape is main's, not this branch's warning list).
        named = r.json().get("columns_ignored") or []
        self.assertIn("pharmacy_note", named,
                      f"the file carried a column nothing reads and the answer said nothing: {r.json()}")


if __name__ == "__main__":
    unittest.main()
