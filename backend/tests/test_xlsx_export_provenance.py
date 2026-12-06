"""An xlsx export says what it is: its title, when it was made, the period and, when one is filtered, the branch.

The PDF carried all of that from `finish_sheet`; the workbook started at the column headers, so a payroll sheet for
November had no month on it and two sales sheets for different periods looked alike. Issue #1459."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_xlsxprov_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'xp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class XlsxProvenanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            b = db.query(Branch).first()
            cls.branch_id, cls.branch_en, cls.branch_ar = b.id, b.name_en, b.name_ar
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sheet(self, query):
        export_guard.reset()
        r = self.c.get(f"/api/reports/export?fmt=xlsx&{query}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        ws = load_workbook(io.BytesIO(r.content)).active
        return [[c for c in row] for row in ws.iter_rows(values_only=True)]

    def text_of(self, rows):
        return " | ".join(str(c) for row in rows for c in row if c not in (None, ""))

    def test_the_attendance_sheet_names_its_month(self):
        for lang in ("en", "ar"):
            with self.subTest(lang=lang):
                rows = self.sheet(f"report_type=attendance&month=2026-11&lang={lang}")
                self.assertIn("2026-11", self.text_of(rows[:4]), "the month sits above the headers, not among the rows")

    def test_a_dated_report_names_its_period_and_issue_stamp(self):
        rows = self.sheet("report_type=sales&date_from=2026-11-01&date_to=2026-11-30&lang=en")
        top = self.text_of(rows[:4])
        self.assertIn("2026-11-01 to 2026-11-30", top)
        self.assertIn("Generated on", top)
        ar = self.text_of(self.sheet("report_type=sales_by_medicine&date_from=2026-11-01&date_to=2026-11-30&lang=ar")[:4])
        self.assertIn("2026-11-01 إلى 2026-11-30", ar)

    def test_a_branch_filter_is_named_and_no_filter_is_not(self):
        with_branch = self.text_of(self.sheet(f"report_type=sales&branch_id={self.branch_id}&lang=en")[:5])
        self.assertIn(self.branch_en, with_branch)
        ar = self.text_of(self.sheet(f"report_type=sales&branch_id={self.branch_id}&lang=ar")[:5])
        self.assertIn(self.branch_ar, ar)
        self.assertNotIn(self.branch_en, self.text_of(self.sheet("report_type=sales&lang=en")[:5]))

    def test_the_header_row_still_sits_directly_above_the_data(self):
        rows = self.sheet("report_type=sales&date_from=2026-11-01&date_to=2026-11-30&lang=en")
        head = next(i for i, r in enumerate(rows) if r and r[0] == "Invoice")
        self.assertGreater(head, 0)  # the title block is above it
        self.assertEqual(rows[head + 1][0], "No records found")  # and the data starts on the very next row


if __name__ == "__main__":
    unittest.main()
