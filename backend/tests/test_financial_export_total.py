"""The financial (expenses) export ends with a total row.

The sheet listed every expense and stopped, so an owner reading the PDF or the Excel against the P&L had to add the
column by hand to see whether the period's expenses were 43,950 or 109,667.50. Every other list export in the report
centre ends with a TOTAL row (daily profit, payables aging, purchases, sales); this one did not.
"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_fintotal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.core.security import hash_password  # noqa: E402


class FinancialExportTotalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            b = Branch(name_en="Main", name_ar="الرئيسي", code="B1", is_main=True)
            db.add(b)
            db.flush()
            db.add(User(username="admin", full_name_en="O", full_name_ar="م", password_hash=hash_password("admin123"), role="admin", branch_id=b.id))
            from datetime import date
            db.add_all([
                Expense(branch_id=b.id, category="rent", description="Rent", amount=18500, expense_date=date(2026, 12, 1), payment_method="bank_transfer"),
                Expense(branch_id=b.id, category="salaries", description="Payroll", amount=24000, expense_date=date(2026, 12, 1), payment_method="bank_transfer"),
                Expense(branch_id=b.id, category="maintenance", description="Fridge", amount=1450, expense_date=date(2026, 12, 2), payment_method="cash"),
            ])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    def setUp(self):
        export_guard.reset()

    def sheet(self, lang="ar"):
        r = self.c.get(f"/api/reports/export?report_type=financial&fmt=xlsx&lang={lang}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return load_workbook(io.BytesIO(r.content)).active

    def row(self, ws, label):
        i = next(i for i in range(1, ws.max_row + 1) if ws.cell(row=i, column=1).value == label)
        return [c.value for c in ws[i]]

    def test_the_expense_sheet_ends_with_the_total(self):
        ws = self.sheet()
        total = self.row(ws, "الإجمالي")
        self.assertEqual(total[5], 43950.0)
        # and the one line under it says what the sheet contains, so it is not read against the P&L as an error
        self.assertTrue(str(ws.cell(row=ws.max_row, column=1).value).startswith("مصروفات مسجلة فقط"))

    def test_the_total_row_is_a_number_so_excel_sums_it(self):
        ws = self.sheet("en")
        total = self.row(ws, "TOTAL")
        self.assertIsInstance(total[5], (int, float))
        self.assertEqual(total[5], 43950.0)


if __name__ == "__main__":
    unittest.main()
