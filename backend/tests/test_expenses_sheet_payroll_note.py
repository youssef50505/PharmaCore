"""The expenses sheet says what it contains: recorded expenses only, while the P&L also deducts payroll that is
expected but not recorded yet. Two totals that differ by design must not read as one being wrong."""
import io
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finexpnote_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fe.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

NOTE_EN = "Recorded expenses only"
NOTE_AR = "مصروفات مسجلة فقط"


class ExpensesSheetPayrollNote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            admin.salary = 9000  # an estimate the P&L will deduct and this sheet cannot
            br = db.query(Branch).order_by(Branch.id).first()
            db.add_all([
                Expense(branch_id=br.id, category="rent", description="Rent", amount=1500,
                        expense_date=date(2026, 11, 3), payment_method="bank_transfer"),
                Expense(branch_id=br.id, category="maintenance", description="Fridge", amount=250,
                        expense_date=date(2026, 11, 4), payment_method="cash"),
            ])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        export_guard.reset()

    def sheet(self, lang):
        r = self.c.get(f"/api/reports/export?report_type=financial&fmt=xlsx&lang={lang}"
                       f"&date_from=2026-11-01&date_to=2026-11-30", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return [row for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True) if any(row)]

    def test_the_note_sits_under_the_total_and_names_payroll(self):
        rows = self.sheet("en")
        labels = [str(r[0]) for r in rows]
        total_at = labels.index("TOTAL")
        note_at = next(i for i, l in enumerate(labels) if l.startswith(NOTE_EN))
        self.assertGreater(note_at, total_at)  # under the total, where the reader compares the two figures
        self.assertIn("payroll", labels[note_at])
        self.assertIn("profit and loss", labels[note_at])
        self.assertAlmostEqual(float(rows[total_at][5]), 1750.0, places=2)

    def test_the_arabic_sheet_carries_the_same_note(self):
        rows = self.sheet("ar")
        labels = [str(r[0]) for r in rows]
        note_at = next(i for i, l in enumerate(labels) if l.startswith(NOTE_AR))
        self.assertGreater(note_at, labels.index("الإجمالي"))
        self.assertIn("مرتبات", labels[note_at])

    def test_the_profit_and_loss_still_names_the_estimated_payroll_it_deducts(self):
        r = self.c.get("/api/reports/profit-loss/export?fmt=xlsx&month=2026-11&lang=en", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        cells = [str(c) for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True)
                 for c in row if c]
        self.assertTrue(any("Estimated payroll" in c for c in cells))
        ar = self.c.get("/api/reports/profit-loss/export?fmt=xlsx&month=2026-11&lang=ar", headers=self.h["admin"])
        self.assertEqual(ar.status_code, 200, ar.text)
        acells = [str(c) for row in load_workbook(io.BytesIO(ar.content)).active.iter_rows(values_only=True)
                  for c in row if c]
        self.assertTrue(any("مرتبات تقديرية" in c for c in acells))


if __name__ == "__main__":
    unittest.main()
