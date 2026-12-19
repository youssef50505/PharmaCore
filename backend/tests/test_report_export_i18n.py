"""Arabic report exports: system-written English words (expense categories, weekdays, payment terms, shifts)
are translated, placeholders stay clean, and English exports are unchanged. Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_export_i18n_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'i18n.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.analytics.report_export import ar_payment_terms, ar_shift_schedule, ar_weekdays  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import build_excel_report  # noqa: E402


class ExportI18nTests(unittest.TestCase):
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
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.tok = r.json()["access_token"]

    def setUp(self):
        export_guard.reset()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows(self, report_type, lang):
        r = self.client.get(f"/api/reports/export?report_type={report_type}&fmt=xlsx&lang={lang}",
                            headers={"Authorization": f"Bearer {self.tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        return list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))

    def test_helpers(self):
        self.assertEqual(ar_payment_terms("Net 30"), "صافي 30 يوم")
        self.assertEqual(ar_payment_terms("net 45 days"), "صافي 45 يوم")
        self.assertEqual(ar_payment_terms("Cash on Delivery"), "عند الاستلام")
        self.assertEqual(ar_payment_terms("خمسة عشر يوم"), "خمسة عشر يوم")
        self.assertEqual(ar_payment_terms(""), "")
        self.assertEqual(ar_weekdays("Friday"), "الجمعة")
        self.assertEqual(ar_weekdays("Friday, Saturday"), "الجمعة، السبت")
        self.assertEqual(ar_weekdays("Someday"), "Someday")
        self.assertEqual(ar_shift_schedule("Morning (09:00 - 17:00)"), "صباحي (09:00 - 17:00)")
        self.assertEqual(ar_shift_schedule("Full Day (09:00 - 18:00)"), "يوم كامل (09:00 - 18:00)")
        self.assertEqual(ar_shift_schedule("Custom 7-3"), "Custom 7-3")

    def test_financial_categories_arabic_and_english_unchanged(self):
        ar = [r[2] for r in self.rows("financial", "ar")[1:]]
        en = [r[2] for r in self.rows("financial", "en")[1:]]
        self.assertTrue(ar and en)
        self.assertTrue({"rent", "salaries", "utilities", "maintenance"} & set(en), "demo data should hold known categories")
        for v in ar:
            self.assertNotIn(v, {"rent", "salaries", "utilities", "maintenance", "marketing", "other"})
        self.assertIn("الإيجار", ar)

    def test_low_stock_category_arabic_for_fixed_list_only(self):
        from app.modules.analytics.report_export import AR_MEDICINE_CATEGORY
        self.assertEqual(AR_MEDICINE_CATEGORY["Diabetes"], "السكري")
        self.assertEqual(len(AR_MEDICINE_CATEGORY), 13)
        ar = [r[2] for r in self.rows("low_stock", "ar")[1:]]
        en = [r[2] for r in self.rows("low_stock", "en")[1:]]
        self.assertTrue(ar and en)
        self.assertEqual(len(ar), len(en))
        # The categories are stored in Arabic now (0103_arabic_medicine_categories), so both exports carry the same
        # words and the old "the two languages differ" check can no longer hold. What this guards is unchanged: every
        # demo row carries a category from the fixed list, never free text.
        known = set(AR_MEDICINE_CATEGORY) | set(AR_MEDICINE_CATEGORY.values())
        for value in ar:
            self.assertIn(value, known, "demo low-stock rows hold a known category")
        for a, e in zip(ar, en):
            self.assertEqual(a, AR_MEDICINE_CATEGORY.get(e, e))

    def test_suppliers_and_aging_payment_terms(self):
        for rt, col in (("suppliers", 3), ("payables_aging", 1)):
            ar = [r[col] for r in self.rows(rt, "ar")[1:]]
            en = [r[col] for r in self.rows(rt, "en")[1:]]
            self.assertTrue(any(str(v).startswith("Net ") for v in en), rt)
            self.assertFalse(any(str(v).startswith("Net ") for v in ar), rt)
            self.assertTrue(any(str(v).startswith("صافي ") for v in ar), rt)

    def test_attendance_arabic_schedule_and_day_off(self):
        rows = self.rows("attendance", "ar")
        body = [r for r in rows[1:] if r[0] != "الإجمالي"]
        self.assertTrue(body)
        for r in body:
            self.assertNotIn(r[2], ("Friday", "Saturday", "Sunday"))
            self.assertNotRegex(str(r[1]), r"^(Morning|Evening|Full Day)")
        self.assertEqual(rows[0][2], "الإجازة الأسبوعية")

    def test_placeholder_dash_has_no_stray_apostrophe(self):
        for lang in ("ar", "en"):
            for r in self.rows("attendance", lang)[1:]:
                for v in r:
                    self.assertNotEqual(v, "'-", lang)
        wb = load_workbook(io.BytesIO(build_excel_report("t", ["a", "b"], [["-", "=1+1"]], lang="en")))
        cells = [c.value for c in wb.active[2]]
        self.assertEqual(cells[0], "-")
        self.assertEqual(cells[1], "'=1+1")  # real formulas are still defused


if __name__ == "__main__":
    unittest.main()
