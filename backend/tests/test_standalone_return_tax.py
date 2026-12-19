"""A stand-alone return invoice's VAT is the figure stored on the return, and the ledger books exactly it (#2074).

The return invoice has no sale, so `refund_tax(ret, sale, sale_items)` has no line to read a tax from and answered 0:
the VAT on goods that came back stayed in the shop's books while the customer got the net price. The return now
carries its own `tax_amount`, and the ledger reads that column - one figure, the one the till handed back.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rtax_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import SaleReturn, User  # noqa: E402
from app.modules.finance import accounting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StandaloneReturnTaxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            cls.branch, cls.user = admin.branch_id, admin.id
        finally:
            db.close()

    def _return(self, refund: str, tax) -> int:
        db = SessionLocal()
        try:
            ret = SaleReturn(sale_id=None, branch_id=self.branch, user_id=self.user, refund_method="cash",
                             refund_amount=refund, tax_amount=tax, created_at=clock.now())
            db.add(ret)
            db.commit()
            return ret.id
        finally:
            db.close()

    def _ledger(self) -> dict:
        """The return effects for the day, as the ledger books them: one row per branch, method and day."""
        db = SessionLocal()
        try:
            lo = datetime.combine(clock.today() - timedelta(days=1), datetime.min.time())
            hi = datetime.combine(clock.today() + timedelta(days=2), datetime.min.time())
            rows = accounting._return_effects(db, lo, hi, None)
            self.assertEqual(1, len(rows), rows)
            return rows[0]
        finally:
            db.close()

    def test_a_standalone_return_books_the_tax_it_hands_back(self):
        # 114.00 back of which 14.00 is VAT: the ledger must book that 14, not zero
        self._return("114.00", "14.00")
        row = self._ledger()
        self.assertEqual(Decimal("14.00"), Decimal(str(row["tax"])))
        self.assertEqual(Decimal("114.00"), Decimal(str(row["total"])))
        # a return with no tax stored adds no tax: the column is the one figure the ledger follows
        self._return("100.00", None)
        row = self._ledger()
        self.assertEqual(Decimal("14.00"), Decimal(str(row["tax"])))
        self.assertEqual(Decimal("214.00"), Decimal(str(row["total"])))


if __name__ == "__main__":
    unittest.main()
