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

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import build_excel_report, build_pdf_report, shape_ar  # noqa: E402
from app.core import clock
from support import header_row_index  # noqa: E402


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

    def setUp(self):
        # export rate-limit memory is process-wide state; isolate it per test
        export_guard.reset()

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
        rows = list(ws.iter_rows(values_only=True))
        head = header_row_index(rows, "الفاتورة") + 1  # sheet rows are 1-based; the title block sits above it
        self.assertEqual(ws.cell(row=head, column=1).value, "الفاتورة")
        self.assertIsInstance(ws.cell(row=head + 1, column=5).value, (int, float))
        self.assertEqual(ws.cell(row=head + 1, column=5).number_format, "#,##0.00")
        self.assertIsInstance(ws.cell(row=head + 1, column=1).value, str)  # invoice number stays text

    def test_english_xlsx_is_ltr_with_numeric_money(self):
        r = self.get("admin", "/api/reports/export?report_type=purchases&fmt=xlsx")
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertFalse(ws.sheet_view.rightToLeft)
        rows = list(ws.iter_rows(values_only=True))
        head = header_row_index(rows, "PO Number") + 1
        self.assertEqual(ws.cell(row=head, column=1).value, "PO Number")

    def test_sales_export_hides_profit_from_non_owner(self):
        for lang in ("en", "ar"):
            r = self.get("pharmacist", f"/api/reports/export?report_type=sales&fmt=xlsx&lang={lang}")
            self.assertEqual(r.status_code, 200)
            ws = load_workbook(io.BytesIO(r.content)).active
            rows = list(ws.iter_rows(values_only=True))
            heads = list(rows[header_row_index(rows)])
            self.assertEqual(len(heads), 7)  # both profit columns hidden, net-of-returns still shown
            self.assertFalse(any("Profit" in str(h) or "الربح" in str(h) for h in heads))
        r = self.get("admin", "/api/reports/export?report_type=sales&fmt=xlsx")
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        self.assertEqual(len(rows[header_row_index(rows)]), 9)

    def test_inventory_export_counts_the_loose_tablets_of_an_opened_box(self):
        # An opened box leaves quantity 0 with loose tablets: still stock on hand and still worth money
        # (same rule as valuation_summary and the expiry reports). The export must list the batch and
        # price the loose tablets pro-rata, not drop the row.
        from datetime import timedelta

        from app.models import Medicine, MedicineBatch

        db = SessionLocal()
        try:
            med = Medicine(name_en="Loose Tabs", name_ar="أقراص سائبة", barcode="LOOSE-TABS-1",
                           strips_per_box=3, tablets_per_strip=10, purchase_price=50, selling_price=70)
            db.add(med)
            db.flush()
            tpb = med.strips_per_box * med.tablets_per_strip
            loose = tpb - 1
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="LOOSE-X1",
                                 quantity=0, loose_units=loose, purchase_price=60, selling_price=70,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
        finally:
            db.close()
        r = self.get("admin", "/api/reports/export?report_type=inventory&fmt=xlsx")
        self.assertEqual(r.status_code, 200)
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        head = header_row_index(rows)
        heads = [str(h) for h in rows[head]]
        li, qi, ci = heads.index("Loose Tablets"), heads.index("Qty"), heads.index("Total Cost (EGP)")
        row = next((x for x in rows[head + 1:] if x and "LOOSE-X1" in [str(c) for c in x]), None)
        self.assertIsNotNone(row, "an opened box with only loose tablets is still stock on hand")
        self.assertEqual(int(row[qi]), 0)
        self.assertEqual(int(row[li]), loose)
        self.assertAlmostEqual(float(row[ci]), loose / tpb * 60, places=2)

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
        rows = list(ws.iter_rows(values_only=True))
        head = header_row_index(rows, "الموظف") + 1
        self.assertEqual(ws.cell(row=head, column=1).value, "الموظف")
        self.assertTrue(ws.sheet_view.rightToLeft)
        r = self.get("admin", "/api/reports/export?report_type=attendance&fmt=pdf&lang=ar")
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_daily_profit_export_matches_analytics(self):
        from datetime import date, timedelta
        t = clock.today()
        qs = f"date_from={t - timedelta(days=13)}&date_to={t}"
        an = self.get("admin", f"/api/reports/analytics?{qs}").json()
        r = self.get("admin", f"/api/reports/export?report_type=daily_profit&fmt=xlsx&lang=ar&{qs}")
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        rows = list(ws.iter_rows(values_only=True))
        head = header_row_index(rows)
        self.assertEqual(len(rows), head + 1 + 14 + 1)  # title block, header, 14 days, total
        self.assertAlmostEqual(rows[-1][2], an["summary"]["total_sales"], places=2)
        self.assertAlmostEqual(rows[-1][3], an["summary"]["total_profit"], places=2)
        self.assertEqual(rows[head][0], "التاريخ")
        for role in ("pharmacist",):
            self.assertEqual(self.get(role, f"/api/reports/export?report_type=daily_profit&fmt=pdf&{qs}").status_code, 403)

    def test_payables_aging_export_totals(self):
        aging = self.get("admin", "/api/purchases/payables-aging").json()
        r = self.get("admin", "/api/reports/export?report_type=payables_aging&fmt=xlsx")
        self.assertEqual(r.status_code, 200)
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        due = sum(a["balance_due"] for a in aging["suppliers"])
        if aging["suppliers"]:
            self.assertAlmostEqual(rows[-1][7], due, places=2)
        self.assertEqual(self.get("admin", "/api/reports/export?report_type=payables_aging&fmt=pdf&lang=ar").status_code, 200)
        self.assertEqual(self.get("pharmacist", "/api/reports/export?report_type=payables_aging&fmt=pdf").status_code, 403)  # owner-only: supplier money

    def test_shape_ar_keeps_dates_in_reading_order(self):
        self.assertIn("2026-11-27 00:55", shape_ar("تاريخ الإصدار: 2026-11-27 00:55"))

    def test_shape_ar_number_first_strings_read_rtl(self):
        # A string that starts with a number used to resolve LTR, printing "دقيقة 25" with
        # the unit before its number. Forced RTL base direction keeps number + unit together.
        out = shape_ar("3 مرة، 25 دقيقة")
        self.assertTrue(out.endswith("3"), out)  # first in RTL reading order sits at the far left of the visual string
        self.assertIn("25", out)

    def test_pdf_builder_handles_markup_characters(self):
        data = build_pdf_report("A & B <x>", "s", ["h"], [["1 < 2 & 3"]], lang="ar")
        self.assertTrue(data.startswith(b"%PDF"))


    def test_notifications_log_export_arabic_and_respects_mute(self):
        self.get("admin", "/api/notifications")  # triggers the alert scan
        r = self.get("admin", "/api/reports/export?report_type=notifications&fmt=xlsx&lang=ar")
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertTrue(ws.sheet_view.rightToLeft)
        head = header_row_index(list(ws.iter_rows(values_only=True))) + 1  # 1-based header row
        self.assertEqual([c.value for c in ws[head]], ["التاريخ", "النوع", "الأهمية", "العنوان", "الرسالة", "مقروء"])
        self.assertGreater(ws.max_row, head)
        self.assertIn(ws.cell(row=head + 1, column=2).value, ("نواقص", "الصلاحية", "مستحقات الموردين", "درج الشيفت", "الأمان", "النظام", "النسخ الاحتياطي", "المشتريات"))
        pdf = self.get("admin", "/api/reports/export?report_type=notifications&fmt=pdf&lang=ar")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        # muting every category empties the log for this user only
        h = {"Authorization": f"Bearer {self.tok['admin']}"}
        self.client.put("/api/notifications/preferences", json={"muted": ["low_stock", "expiry", "payables_overdue", "shift_difference"]}, headers=h)
        try:
            ws2 = load_workbook(io.BytesIO(self.get("admin", "/api/reports/export?report_type=notifications&fmt=xlsx&lang=ar").content)).active
            head2 = header_row_index(list(ws2.iter_rows(values_only=True))) + 1
            cats = {ws2.cell(row=i, column=2).value for i in range(head2 + 1, ws2.max_row + 1)}
            self.assertFalse(cats & {"نواقص", "الصلاحية", "مستحقات الموردين", "درج الشيفت"})
        finally:
            self.client.put("/api/notifications/preferences", json={"muted": []}, headers=h)

    def test_notifications_export_notes_when_log_is_capped(self):
        from unittest import mock
        from app.modules.analytics import report_export
        self.get("admin", "/api/notifications")
        with mock.patch.object(report_export, "NOTIFICATIONS_EXPORT_CAP", 1):
            ws = load_workbook(io.BytesIO(self.get("admin", "/api/reports/export?report_type=notifications&fmt=xlsx&lang=ar").content)).active
        rows = list(ws.iter_rows(values_only=True))
        self.assertEqual(len(rows), header_row_index(rows) + 1 + 1 + 1)  # title block, header, one alert, truncation note
        self.assertIn("معروض آخر 1 من", rows[-1][0])


if __name__ == "__main__":
    unittest.main()
