"""Report exports: every report type against every role, empty ranges, Arabic headers and the row cap.

Cost and profit are see_profit data: a role without it never gets a cost/profit/margin/purchase-price column in any
report, in English or Arabic. Owner-only reports answer 403 to everyone else.
"""
import io
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exmatrix_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'exm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.analytics import report_export  # noqa: E402
from app.modules.analytics.report_export import SHEET_BUILDERS  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

OWNER_ONLY = {"daily_profit", "financial", "payables_aging"}
LEAK_WORDS = re.compile(r"cost|profit|margin|purchase price|تكلفة|ربح|هامش|سعر الشراء", re.I)
ARABIC = re.compile(r"[\u0600-\u06FF]")


class ExportMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.tok = {}
        for u, p in (("admin", "admin123"), ("pharmacist", "pharma123"), ("inventory", "inv123")):
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (u, r.text)
            cls.tok[u] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def export(self, user, rt, lang="en", extra=""):
        export_guard.reset()
        return self.c.get(f"/api/reports/export?report_type={rt}&fmt=xlsx&lang={lang}{extra}", headers=self.tok[user])

    def grid(self, resp):
        self.assertEqual(resp.status_code, 200, resp.text)
        ws = load_workbook(io.BytesIO(resp.content)).active
        return [[c.value for c in row] for row in ws.iter_rows()]

    def header_row(self, grid, first_cell_hint=None):
        """The header is the first row with every cell filled, after the title block."""
        for row in grid:
            if row and all(c not in (None, "") for c in row) and len(row) > 1:
                return [str(c) for c in row]
        self.fail(f"no header row in {grid[:4]}")

    def test_owner_only_reports_refuse_other_roles(self):
        for user in ("pharmacist", "inventory"):
            for rt in OWNER_ONLY:
                r = self.export(user, rt)
                self.assertEqual(r.status_code, 403, f"{user} {rt}: {r.status_code}")

    def test_no_cost_or_profit_column_for_roles_without_see_profit(self):
        for user in ("pharmacist", "inventory"):
            for rt in sorted(set(SHEET_BUILDERS) - OWNER_ONLY - {"attendance", "notifications"}):
                for lang in ("en", "ar"):
                    r = self.export(user, rt, lang)
                    if r.status_code == 403:  # a role may lack the report entirely, which is also no leak
                        continue
                    header = self.header_row(self.grid(r))
                    self.assertFalse(LEAK_WORDS.search(" ".join(header)), f"{user} {rt} {lang}: {header}")

    def test_owner_header_is_a_superset_of_the_restricted_one(self):
        for rt in ("sales", "inventory", "low_stock", "expired"):
            owner = self.header_row(self.grid(self.export("admin", rt)))
            ph = self.header_row(self.grid(self.export("pharmacist", rt)))
            self.assertGreater(len(owner), len(ph), f"{rt}: owner {owner} vs pharmacist {ph}")
            self.assertTrue(set(ph) <= set(owner), f"{rt}: {ph} not inside {owner}")

    def test_arabic_headers_for_every_report_the_owner_can_export(self):
        for rt in sorted(SHEET_BUILDERS):
            header = self.header_row(self.grid(self.export("admin", rt, "ar")))
            untranslated = [h for h in header if not ARABIC.search(h)]
            self.assertEqual(untranslated, [], f"{rt}: headers left in English: {untranslated}")

    def test_empty_range_gives_a_no_records_row_in_both_languages(self):
        far = "&date_from=2005-01-01&date_to=2005-01-02"
        for rt in ("sales", "financial", "purchases"):
            en = self.grid(self.export("admin", rt, "en", far))
            ar = self.grid(self.export("admin", rt, "ar", far))
            self.assertTrue(any(r and r[0] == "No records found" for r in en), f"{rt} en: {en}")
            self.assertTrue(any(r and r[0] == "لا توجد بيانات" for r in ar), f"{rt} ar: {ar}")

    def test_daily_profit_empty_range_is_a_row_per_day_of_zeros(self):
        grid = self.grid(self.export("admin", "daily_profit", "en", "&date_from=2005-01-01&date_to=2005-01-02"))
        days = [r for r in grid if r and str(r[0]).startswith("2005-")]
        self.assertEqual([r[0] for r in days], ["2005-01-01", "2005-01-02"])
        self.assertTrue(all(all(v == 0 for v in r[1:4]) for r in days))  # invoices, sales, profit
        self.assertTrue(all(r[4] == "-" for r in days))  # nothing sold, so there is no margin to show
        total = next(r for r in grid if r and r[0] == "TOTAL")
        self.assertEqual(list(total[1:4]), [0, 0, 0])
        self.assertEqual(total[4], "-")

    def test_pdf_empty_range_and_restricted_role_still_render(self):
        export_guard.reset()
        r = self.c.get("/api/reports/export?report_type=sales&fmt=pdf&lang=ar&date_from=2005-01-01&date_to=2005-01-02",
                       headers=self.tok["pharmacist"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_sales_cap_note_for_owner_and_restricted_role_keeps_columns_aligned(self):
        with mock.patch.object(report_export, "SALES_EXPORT_CAP", 1):
            owner = self.grid(self.export("admin", "sales", "en"))
            ph = self.grid(self.export("pharmacist", "sales", "en"))
        for grid, label in ((owner, "owner"), (ph, "pharmacist")):
            body = [r for r in grid if r and r[0] and str(r[0]).startswith("Showing the latest 1 of")]
            self.assertEqual(len(body), 1, f"{label}: no cap note in {grid[-4:]}")
        self.assertEqual(len(owner[-1]), len(self.header_row(owner)))
        self.assertEqual(len(ph[-1]), len(self.header_row(ph)))

    def test_cap_note_total_still_covers_every_invoice(self):
        with mock.patch.object(report_export, "SALES_EXPORT_CAP", 1):
            capped = self.grid(self.export("admin", "sales", "en"))
        full = self.grid(self.export("admin", "sales", "en"))
        total_row = lambda g: next(r for r in g if r and str(r[0]).startswith(("Total", "TOTAL", "Grand")))  # noqa: E731
        self.assertEqual(total_row(capped)[4], total_row(full)[4])

    def test_wide_but_allowed_range_works_and_a_longer_one_is_refused(self):
        ok = self.export("admin", "sales", "en", "&date_from=2024-01-01&date_to=2024-12-31")
        self.assertEqual(ok.status_code, 200, ok.text)
        too_long = self.export("admin", "sales", "en", "&date_from=2000-01-01&date_to=2030-01-01")
        self.assertEqual(too_long.status_code, 400, too_long.text)


if __name__ == "__main__":
    unittest.main()
