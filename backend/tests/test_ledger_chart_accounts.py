"""The chart of accounts the owner's ledger page lists: the payroll books added three accounts, and they have to be
there with a name in both languages and the right side of the sheet, or the owner sees a code with no name.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_chart_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ChartOfAccounts(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def accounts(self):
        r = self.c.get("/api/ledger/accounts", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return {row["code"]: row for row in r.json()}

    def test_the_payroll_books_accounts_are_listed_with_a_name_on_the_right_side(self):
        a = self.accounts()
        self.assertEqual((a["2200"]["type"], a["2200"]["name_en"], a["2200"]["name_ar"]),
                         ("liability", "Insurance payable", "تأمينات مستحقة للموظفين"))
        self.assertEqual((a["2210"]["type"], a["2210"]["name_en"], a["2210"]["name_ar"]),
                         ("liability", "Income tax payable", "ضرائب كسب العمل المستحقة"))
        self.assertEqual((a["1300"]["type"], a["1300"]["name_en"], a["1300"]["name_ar"]),
                         ("asset", "Employee advances", "سلف الموظفين"))

    def test_the_codes_are_in_order_so_the_page_reads_like_a_statement(self):
        codes = list(self.accounts())
        self.assertEqual(codes, sorted(codes))
        self.assertIn("1300", codes)


if __name__ == "__main__":
    unittest.main()
