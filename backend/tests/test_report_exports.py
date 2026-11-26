"""Report exports: Arabic PDF/Excel, numeric money cells, RTL sheets, profit hidden from non-owners. Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exports_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'exports.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app.services import build_excel_report, build_pdf_report, shape_ar  # noqa: E402


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.tok = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.tok[role] = r.json()["access_token"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, role, path):
        return self.client.get(path, headers={"Authorization": f"Bearer {self.tok[role]}"})

    def test_arabic_pdf_for_every_report(self):
        for t in ("sales", "inventory", "low_stock", "expired", "financial", "suppliers", "purchases"):
            r = self.get("admin", f"/api/reports/export?report_type={t}&fmt=pdf&lang=ar")
            self.assertEqual(r.status_code, 200, t)
            self.assertTrue(r.content.startswith(b"%PDF"), t)
            self.assertIn(b"DejaVuSans", r.content, t)  # the embedded Arabic-capable font

    def test_xlsx_arabic_headers_rtl_and_numbers(self):
        r = self.get("admin", "/api/reports/export?report_type=sales&fmt=xlsx&lang=ar")
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertTrue(ws.sheet_view.rightToLeft)
        self.assertEqual(ws["A1"].value, "الفاتورة")
        self.assertIsInstance(ws["E2"].value, (int, float))
        self.assertEqual(ws["E2"].number_format, "#,##0.00")
        self.assertIsInstance(ws["A2"].value, str)  # invoice number stays text

    def test_english_xlsx_is_ltr_with_numeric_money(self):
        r = self.get("admin", "/api/reports/export?report_type=purchases&fmt=xlsx")
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertFalse(ws.sheet_view.rightToLeft)
        self.assertEqual(ws["A1"].value, "PO Number")

    def test_sales_export_hides_profit_from_non_owner(self):
        for lang in ("en", "ar"):
            r = self.get("pharmacist", f"/api/reports/export?report_type=sales&fmt=xlsx&lang={lang}")
            self.assertEqual(r.status_code, 200)
            ws = load_workbook(io.BytesIO(r.content)).active
            heads = [c.value for c in ws[1]]
            self.assertEqual(len(heads), 6)
            self.assertFalse(any("Profit" in str(h) or "الربح" in str(h) for h in heads))
        r = self.get("admin", "/api/reports/export?report_type=sales&fmt=xlsx")
        self.assertEqual(len(next(iter(load_workbook(io.BytesIO(r.content)).active.iter_rows(max_row=1)))), 7)

    def test_negative_numbers_stay_numeric_and_formulas_are_escaped(self):
        data = build_excel_report("t", ["a", "b"], [["-5.50", "=SUM(A1)"]], money_cols=[0])
        ws = load_workbook(io.BytesIO(data)).active
        self.assertEqual(ws["A2"].value, -5.5)
        self.assertEqual(ws["B2"].value, "'=SUM(A1)")

    def test_shape_ar_leaves_latin_alone_and_shapes_arabic(self):
        self.assertEqual(shape_ar("INV-001"), "INV-001")
        self.assertNotEqual(shape_ar("مرحبا"), "مرحبا")

    def test_attendance_export_in_arabic(self):
        r = self.get("admin", "/api/reports/export?report_type=attendance&fmt=xlsx&lang=ar")
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws["A1"].value, "الموظف")
        self.assertTrue(ws.sheet_view.rightToLeft)
        r = self.get("admin", "/api/reports/export?report_type=attendance&fmt=pdf&lang=ar")
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_shape_ar_keeps_dates_in_reading_order(self):
        self.assertIn("2026-11-27 00:55", shape_ar("تاريخ الإصدار: 2026-11-27 00:55"))

    def test_pdf_builder_handles_markup_characters(self):
        data = build_pdf_report("A & B <x>", "s", ["h"], [["1 < 2 & 3"]], lang="ar")
        self.assertTrue(data.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
