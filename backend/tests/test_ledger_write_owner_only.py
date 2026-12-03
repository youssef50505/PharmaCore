"""The ledger's write endpoints are owner-only. see_profit is a read capability the owner can grant to one
employee (the staff page offers it), so gating a ledger write on it lets that employee rewrite the books.

Found in the file-by-file pass: ledger_api._owner used can_see_profit for PUT opening-balances, period close
and period reopen, while every other owner-only write in the app checks is_owner."""
import os
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ledgerwrite_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lw.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.finance.api import ledger_api  # noqa: E402


class LedgerWriteOwnerOnlyTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        b = Branch(name_en="Main", name_ar="الرئيسي", code="M1")
        self.db.add(b)
        self.db.flush()
        self.owner = User(username="owner", password_hash=hash_password("owner123456"), full_name_en="Owner",
                          full_name_ar="المالك", role="admin", branch_id=b.id)
        # a pharmacist the owner granted profit visibility to, exactly as the staff page allows
        self.pharm = User(username="pharm", password_hash=hash_password("pharm123456"), full_name_en="Pharm",
                          full_name_ar="صيدلي", role="pharmacist", branch_id=b.id, perm_allow='["see_profit"]')
        self.db.add_all([self.owner, self.pharm])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        engine.dispose()

    def _body(self):
        return ledger_api.OpeningBalancesIn(as_of=date(2026, 11, 1), cash=Decimal("1000"), bank=Decimal("0"),
                                           inventory=Decimal("500"), receivables=Decimal("0"),
                                           insurance_receivables=Decimal("0"), payables=Decimal("0"), note="opening")

    def test_a_non_owner_with_see_profit_cannot_write_opening_balances(self):
        with self.assertRaises(ApiError) as ctx:
            ledger_api.set_opening_balances(self._body(), db=self.db, current_user=self.pharm)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_a_non_owner_with_see_profit_cannot_close_a_month(self):
        with self.assertRaises(ApiError) as ctx:
            ledger_api.close_period("2026-10", ledger_api.CloseIn(note=""), db=self.db, current_user=self.pharm)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_a_non_owner_with_see_profit_cannot_reopen_a_month(self):
        ledger_api.close_period("2026-10", ledger_api.CloseIn(note=""), db=self.db, current_user=self.owner)
        with self.assertRaises(ApiError) as ctx:
            ledger_api.reopen_period("2026-10", ledger_api.ReopenIn(reason="test"), db=self.db, current_user=self.pharm)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_the_owner_still_writes_all_three(self):
        out = ledger_api.set_opening_balances(self._body(), db=self.db, current_user=self.owner)
        self.assertTrue(out["recorded"])
        self.assertEqual(out["cash"], 1000.0)
        closed = ledger_api.close_period("2026-10", ledger_api.CloseIn(note=""), db=self.db, current_user=self.owner)
        self.assertEqual(closed["month"], "2026-10")
        reopened = ledger_api.reopen_period("2026-10", ledger_api.ReopenIn(reason="fix"), db=self.db, current_user=self.owner)
        self.assertTrue(reopened["reopened"])


if __name__ == "__main__":
    unittest.main()
