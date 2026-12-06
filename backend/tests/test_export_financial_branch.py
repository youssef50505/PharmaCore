"""The financial report export must respect the branch filter (it used to list every branch's expenses)."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finexp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'finexp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def descriptions(resp):
    ws = load_workbook(io.BytesIO(resp.content)).active
    # the sheet closes with a TOTAL row whose label sits in column 1, then a one-line note about payroll;
    # neither is an expense (an expense row always has a description)
    # a title block (what, when, period, branch) sits above the header row since #1459: the rows start under the header
    header = next(i for i in range(1, ws.max_row + 1) if ws.cell(row=i, column=4).value == "Description")
    return {ws.cell(row=i, column=4).value for i in range(header + 1, ws.max_row + 1)
            if ws.cell(row=i, column=1).value != "TOTAL" and ws.cell(row=i, column=4).value is not None}


class FinancialExportBranchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            actor = db.query(User).filter(User.username == "shift").one()
            actor.perm_allow = json.dumps(["finance"])
            db.query(Expense).delete()
            db.add_all([
                Expense(branch_id=1, category="rent", description="EXP-B1-ONLY", amount=10.0, recorded_by=1),
                Expense(branch_id=2, category="rent", description="EXP-B2-ONLY", amount=20.0, recorded_by=1),
            ])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_owner_branch_filter_applies(self):
        h = login(self.c, "admin", "admin123")
        r = self.c.get("/api/reports/export?report_type=financial&fmt=xlsx&branch_id=1", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(descriptions(r), {"EXP-B1-ONLY"})

    def test_owner_without_filter_sees_all(self):
        h = login(self.c, "admin", "admin123")
        r = self.c.get("/api/reports/export?report_type=financial&fmt=xlsx", headers=h)
        self.assertEqual(descriptions(r), {"EXP-B1-ONLY", "EXP-B2-ONLY"})

    def test_date_range_applies(self):
        from datetime import date, timedelta
        db = SessionLocal()
        try:
            db.add(Expense(branch_id=1, category="rent", description="EXP-OLD", amount=5.0, recorded_by=1,
                           expense_date=clock.today() - timedelta(days=200)))
            db.commit()
        finally:
            db.close()
        h = login(self.c, "admin", "admin123")
        recent = (clock.today() - timedelta(days=30)).isoformat()
        r = self.c.get(f"/api/reports/export?report_type=financial&fmt=xlsx&date_from={recent}&date_to={clock.today().isoformat()}", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(descriptions(r), {"EXP-B1-ONLY", "EXP-B2-ONLY"})
        r = self.c.get("/api/reports/export?report_type=financial&fmt=xlsx", headers=h)
        self.assertIn("EXP-OLD", descriptions(r))
        db = SessionLocal()
        try:
            db.query(Expense).filter(Expense.description == "EXP-OLD").delete()  # keep the other tests' data as they expect
            db.commit()
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
