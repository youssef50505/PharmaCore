"""The change float is money in the drawer, so the books move it there and back.

A shift opens with 500 of change float taken out of the safe: that is a transfer between two asset accounts, not
income and not an expense. While the shift is open the drawer holds it; when the shift closes the float goes back to
the safe and the drawer is left with only the day's net cash (#1882).

Hand arithmetic, to the piaster:
  open   : 1000 debit 500, 1005 credit 500  -> drawer 500, safe -500 (the safe had nothing recorded yet)
  close  : 1005 debit 500, 1000 credit 500  -> drawer 0,   safe 0
No income account and no expense account moves at any point.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shift_float_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'float.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Shift, User  # noqa: E402
from app.modules.finance.ledger import ACCOUNTS, journal, trial_balance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

DRAWER = "1000"
FLOAT_SAFE = "1005"


def _balances(db, branch_id=None):
    entries = journal(db, date(2019, 7, 1), date(2019, 7, 31), branch_id=branch_id)
    tb = trial_balance(entries)
    return {row["code"]: row["balance"] for row in tb["accounts"]}


class ShiftFloatInBooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Shift).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            cls.branch = db.query(Branch).order_by(Branch.id).first().id
            # an open shift holding 500 of float
            db.add(Shift(branch_id=cls.branch, opened_by=admin.id, opened_at=datetime(2019, 7, 10, 8, 0),
                         opening_cash=500.0, status="open", notes=""))
            # a closed shift that opened with 500 and closed the same day
            db.add(Shift(branch_id=cls.branch, opened_by=admin.id, opened_at=datetime(2019, 7, 11, 8, 0),
                         opening_cash=500.0, closed_by=admin.id, closed_at=datetime(2019, 7, 11, 22, 0),
                         expected_cash=500.0, counted_cash=500.0, difference=0.0, status="closed", notes=""))
            # a shift with no float at all: nothing to move, and no zero entry either (closed, so the branch keeps
            # its one open shift)
            db.add(Shift(branch_id=cls.branch, opened_by=admin.id, opened_at=datetime(2019, 7, 12, 8, 0),
                         opening_cash=0.0, closed_by=admin.id, closed_at=datetime(2019, 7, 12, 22, 0),
                         expected_cash=0.0, counted_cash=0.0, difference=0.0, status="closed", notes=""))
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_float_safe_account_exists_and_is_an_asset(self):
        self.assertEqual(ACCOUNTS[FLOAT_SAFE][0], "Change float safe")
        self.assertEqual(ACCOUNTS[FLOAT_SAFE][1], "خزنة الفكة")
        self.assertEqual(ACCOUNTS[FLOAT_SAFE][2], "asset")

    def test_the_open_shift_drawer_holds_its_float_and_the_safe_lends_it(self):
        db = SessionLocal()
        try:
            bal = _balances(db, self.branch)
            # the open shift's 500 sits in the drawer, and the closed shift's float has already gone back
            self.assertEqual(float(bal[DRAWER]), 500.0)
            self.assertEqual(float(bal[FLOAT_SAFE]), -500.0)
            self.assertEqual(float(bal[DRAWER]) + float(bal[FLOAT_SAFE]), 0.0,
                             "a transfer between two asset accounts creates and destroys nothing")
        finally:
            db.close()

    def test_no_income_or_expense_account_moves(self):
        db = SessionLocal()
        try:
            bal = _balances(db, self.branch)
            for code, (_, _, kind) in ACCOUNTS.items():
                if kind in ("income", "expense"):
                    self.assertEqual(float(bal.get(code, 0)), 0.0, f"{code} moved on a change-float transfer")
        finally:
            db.close()
