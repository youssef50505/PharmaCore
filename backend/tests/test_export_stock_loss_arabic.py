"""An Arabic financial sheet must not print the system's own English words (issue #1479).

A stock write-off carries `category="damage_loss"` and `payment_method="internal"`. Both fell through the Arabic
translation maps, so the one line that explains a stock loss read as two English keys in a document the owner signs.
Isolated temporary SQLite database.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_arloss_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'arloss.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StockLossArabicExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            br = db.query(Branch).order_by(Branch.id).first()
            db.add(Expense(branch_id=br.id, category="damage_loss", description="Damaged stock write-off (1 units)",
                           amount=52, expense_date=date(2026, 11, 5), payment_method="internal"))
            db.commit()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sheet(self, lang):
        r = self.c.get(f"/api/reports/export?report_type=financial&fmt=xlsx&lang={lang}"
                       f"&date_from=2026-11-01&date_to=2026-11-30", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return [row for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True) if any(row)]

    def test_the_arabic_sheet_names_a_stock_loss_in_arabic(self):
        rows = self.sheet("ar")
        cells = [str(c) for row in rows for c in row if c is not None]
        self.assertIn("تلف مخزون", cells)          # the category
        self.assertIn("بدون حركة نقدية", cells)     # the method: no money moved
        self.assertNotIn("damage_loss", cells)     # no English key left in an Arabic document
        self.assertNotIn("internal", cells)

    def test_the_english_sheet_still_says_the_key_it_always_did(self):
        rows = self.sheet("en")
        cells = [str(c) for row in rows for c in row if c is not None]
        self.assertIn("damage_loss", cells)        # unchanged for the English reader and for any script reading it
        self.assertIn("internal", cells)


if __name__ == "__main__":
    unittest.main()
