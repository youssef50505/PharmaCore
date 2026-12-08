"""The expense register says what the daily closing says: written here, dated elsewhere (#2146).

The closing has printed this block since the day its expense figures moved onto `expense_date`: the figures belong to
the day the owner put on the row, and the cash that left a drawer on the written day is stated beside them instead of
being dropped. The register printed only the dated rows, so a reader who never opens the closing met a 150.00 expense
on the day it was written and had nothing telling them it was dated another day.

Both pages now read one function. No number on either page changes: the period's own total stays on `expense_date`.
Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_elsewhere_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'elsewhere.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.finance.finance_service import EXPENSE_CATEGORIES  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExpenseWrittenElsewhere(unittest.TestCase):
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
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, login.text
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _register(self, day):
        r = self.c.get(f"/api/finance/expenses?date_from={day.isoformat()}&date_to={day.isoformat()}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def _closing(self, day):
        r = self.c.get(f"/api/finance/daily-closing?day={day.isoformat()}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def test_the_register_names_an_expense_written_here_and_dated_elsewhere(self):
        today = clock.today()
        yesterday = today - timedelta(days=1)
        before_yesterday = self._register(yesterday)["count"]
        before_today = self._register(today)["written_here_dated_elsewhere"]
        r = self.c.post("/api/finance/expenses", headers=self.h,
                        json={"branch_id": 1, "category": sorted(EXPENSE_CATEGORIES)[0],
                              "description": "batteries for the till", "amount": 150.0,
                              "payment_method": "cash", "expense_date": yesterday.isoformat()})
        self.assertEqual(200, r.status_code, r.text)

        # the day it belongs to: the row is in the period's own list, and nothing is "elsewhere"
        dated = self._register(yesterday)
        self.assertEqual(before_yesterday + 1, dated["count"], dated)
        self.assertEqual(150.0, sum(e["amount"] for e in dated["expenses"]), dated)
        self.assertEqual({"count": 0, "total": 0.0, "cash": 0.0}, dated["written_here_dated_elsewhere"], dated)

        # the day it was written: no expense of that date, and the block grew by exactly the 150.00 that was written
        # here and dated there - the seed's own rows are already in it, so the figure is the difference, not the total
        written = self._register(today)["written_here_dated_elsewhere"]
        self.assertEqual(before_today["count"] + 1, written["count"], written)
        self.assertEqual(round(before_today["total"] + 150.0, 2), written["total"], written)
        self.assertEqual(round(before_today["cash"] + 150.0, 2), written["cash"], written)

    def test_the_register_and_the_closing_print_the_same_block(self):
        """One function behind both: the day the closing prints and the day the register prints agree to the piastre."""
        for day in (clock.today() - timedelta(days=1), clock.today()):
            reg = self._register(day)["written_here_dated_elsewhere"]
            clo = self._closing(day)["expenses"]["written_here_dated_elsewhere"]
            self.assertEqual(clo["count"], reg["count"], day)
            self.assertEqual(clo["total"], reg["total"], day)
            self.assertEqual(clo["cash"], reg["cash"], day)


if __name__ == "__main__":
    unittest.main()
