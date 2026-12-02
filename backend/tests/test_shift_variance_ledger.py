"""Shift drawer variance in the ledger: a closed shift's counted-vs-expected difference reconciles
book cash with the drawer - a shortage is a 6600 expense against cash 1000, an overage is 4700 income.
Open shifts post nothing; branch-filtered journals see only their branch's variances."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shiftvar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Shift, User  # noqa: E402
from app.modules.finance.ledger import journal, trial_balance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ShiftVarianceLedgerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Shift).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            branches = db.query(Branch).order_by(Branch.id).all()
            b1, b2 = branches[0].id, (branches[1].id if len(branches) > 1 else branches[0].id)
            cls.b1, cls.b2 = b1, b2
            specs = [
                # (branch, closed day, difference)  -> expected posting
                (b1, datetime(2019, 7, 10, 22, 0), -25.50),   # shortage
                (b1, datetime(2019, 7, 11, 22, 0), 10.00),    # overage
                (b1, datetime(2019, 7, 12, 22, 0), 0.004),    # rounds to nothing: no entry
                (b2, datetime(2019, 7, 10, 23, 0), -7.00),    # another branch's shortage
            ]
            for i, (br, closed, diff) in enumerate(specs, 1):
                db.add(Shift(branch_id=br, opened_by=admin.id, opened_at=datetime(2019, 7, 10, 8, 0),
                             opening_cash=100.0, closed_by=admin.id, closed_at=closed,
                             expected_cash=100.0, counted_cash=100.0 + diff, difference=diff, status="closed",
                             notes="", difference_reason="counted"))
            # an open shift with a stale stored difference posts nothing
            db.add(Shift(branch_id=b1, opened_by=admin.id, opened_at=datetime(2019, 7, 12, 8, 0),
                         opening_cash=50.0, difference=-99.0, status="open"))
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _variances(self, branch_id=None):
        db = SessionLocal()
        try:
            return [e for e in journal(db, date(2019, 7, 1), date(2019, 7, 31), branch_id=branch_id)
                    if e["source"] == "shift_variance"]
        finally:
            db.close()

    def test_shortage_posts_6600_against_cash(self):
        entries = self._variances(branch_id=self.b1)
        short = next(e for e in entries if "shortage" in e["memo"])
        self.assertEqual(short["date"], date(2019, 7, 10))
        self.assertEqual([(a, float(d), float(c)) for a, d, c in short["lines"]], [("6600", 25.5, 0.0), ("1000", 0.0, 25.5)])

    def test_overage_posts_cash_against_4700(self):
        entries = self._variances(branch_id=self.b1)
        over = next(e for e in entries if "overage" in e["memo"])
        self.assertEqual(over["date"], date(2019, 7, 11))
        self.assertEqual([(a, float(d), float(c)) for a, d, c in over["lines"]], [("1000", 10.0, 0.0), ("4700", 0.0, 10.0)])

    def test_rounds_to_zero_and_open_shifts_post_nothing(self):
        entries = self._variances(branch_id=self.b1)
        self.assertEqual(len(entries), 2)  # shortage + overage only
        self.assertFalse(any("99" in e["memo"] or any(abs(l[1]) == 99.0 or abs(l[2]) == 99.0 for l in e["lines"]) for e in entries))

    def test_branch_filter_sees_only_its_own(self):
        b1 = self._variances(branch_id=self.b1)
        b2 = self._variances(branch_id=self.b2)
        self.assertEqual(len(b2), 1)
        self.assertEqual(float(b2[0]["lines"][0][1]), 7.0)
        self.assertEqual(len(self._variances()), 3)  # unfiltered: both branches

    def test_journal_stays_balanced(self):
        db = SessionLocal()
        try:
            tb = trial_balance(journal(db, date(2019, 7, 1), date(2019, 7, 31)))
            self.assertAlmostEqual(tb["total_debit"], tb["total_credit"], places=2)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
