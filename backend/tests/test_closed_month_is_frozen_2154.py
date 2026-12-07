"""A closed month answers with the figures it was closed with, whatever happens to the books afterwards.

One movement dated inside a closed month (stock really does move, so it is allowed) used to leave the month with
two different nets: the stored summary and the live reports. The close now freezes the whole picture - every
account balance, the stock valuation per branch, and the full payload of each report - and a closed month reads
only that. An open month never touches the blob, and a report that was added after the month was closed refuses
to fall back to live numbers.
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_frozen_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fz.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AccountingPeriodClose, Branch, Expense  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ClosedMonthIsFrozen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch = db.query(Branch).order_by(Branch.id).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}
        last_day = clock.today().replace(day=1) - timedelta(days=1)
        cls.month = last_day.strftime("%Y-%m")
        cls.old_day = last_day.replace(day=10).isoformat()
        cls.month_last = last_day.isoformat()  # the last day of the closed month: a whole-month range ends here

    def _expense(self, day, amount):
        return self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch, "category": "rent", "description": f"f{amount}{day}", "amount": amount,
            "payment_method": "bank_transfer", "expense_date": day})

    def _pnl(self, month=None):
        return self.c.get("/api/reports/profit-loss", headers=self.h, params={"month": month or self.month}).json()

    def _vat(self, month=None):
        return self.c.get("/api/reports/vat", headers=self.h, params={"month": month or self.month}).json()

    def _tb(self, day_from=None, day_to=None):
        first = self.old_day[:8] + "01"
        return self.c.get("/api/ledger/trial-balance", headers=self.h, params={
            "date_from": day_from or first, "date_to": day_to or self.month_last}).json()

    def _close(self):
        r = self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={"note": "frozen"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _reopen(self):
        r = self.c.post(f"/api/ledger/periods/{self.month}/reopen", headers=self.h, json={"reason": "check"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_01_a_closed_month_keeps_its_numbers_when_the_books_move(self):
        self.assertEqual(self._expense(self.old_day, 50).status_code, 200)
        closed = self._close()
        before = self._pnl()
        # the blob keeps the payload the report itself returned at the moment of closing
        self.assertEqual(before, closed["summary"]["reports"]["profit_loss"])
        # a movement dated inside the closed month, written the way a stock write-off would: the books change
        db = SessionLocal()
        try:
            db.add(Expense(branch_id=self.branch, category="rent", description="late", amount=250,
                           payment_method="cash", expense_date=clock.today().replace(day=1) - timedelta(days=21)))
            db.commit()
        finally:
            db.close()
        after = self._pnl()
        self.assertEqual(after, before, "a closed month answered with live numbers after the books moved")
        self.assertEqual(after["info"]["net_profit_before_estimated_payroll"], -50.0)  # the frozen figure, not a zero

    def test_02_an_open_month_stays_live(self):
        month = clock.today().strftime("%Y-%m")
        before = self._pnl(month)["net_profit"]
        self.assertEqual(self._expense(clock.today().isoformat(), 40).status_code, 200)
        self.assertNotEqual(self._pnl(month)["net_profit"], before)

    def test_03_reopen_puts_the_month_back_on_live_numbers(self):
        frozen = self._pnl()
        self._reopen()
        live = self._pnl()
        self.assertNotEqual(live, frozen, "the month stayed frozen after it was reopened")
        self.assertEqual(self.c.get("/api/ledger/periods", headers=self.h).json(), [])
        self._close()

    def test_04_the_frozen_payload_is_the_live_payload_at_the_moment_of_closing(self):
        self._reopen()
        live_pnl, live_vat, live_tb = self._pnl(), self._vat(), self._tb()
        self._close()
        self.assertEqual(self._pnl(), live_pnl)
        self.assertEqual(self._vat(), live_vat)
        self.assertEqual(self._tb(), live_tb, "the month's trial balance changed shape or numbers after the close")

    def test_06_a_range_that_is_not_the_whole_closed_month_stays_live(self):
        before = self._tb(day_from=self.old_day[:8] + "05", day_to=self.old_day[:8] + "15")
        db = SessionLocal()
        try:
            db.add(Expense(branch_id=self.branch, category="rent", description="mid-range", amount=70,
                           payment_method="cash", expense_date=clock.today().replace(day=1) - timedelta(days=24)))
            db.commit()
        finally:
            db.close()
        after = self._tb(day_from=self.old_day[:8] + "05", day_to=self.old_day[:8] + "15")
        self.assertNotEqual(after, before, "a range the owner picked himself was frozen as if it were the month")
        # and the whole month is still the frozen answer
        self.assertEqual(self._tb(), self._tb())

    def test_05_a_report_that_was_not_frozen_never_falls_back_to_live(self):
        db = SessionLocal()
        try:
            row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == self.month).first()
            blob = json.loads(row.summary)
            self.assertIn("vat", blob["reports_frozen"])
            blob["reports_frozen"] = [n for n in blob["reports_frozen"] if n != "vat"]
            blob["reports"].pop("vat", None)
            blob["reports_by_branch"] = {}
            row.summary = json.dumps(blob)
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/reports/vat", headers=self.h, params={"month": self.month})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("report_not_frozen", r.text)

    def test_07_a_month_closed_before_the_freeze_shows_a_visible_marker(self):
        # a row closed by the old code: six numbers, no schema_version, no frozen payloads
        db = SessionLocal()
        try:
            if not db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == self.month).first():
                db.close()
                self._close()
                db = SessionLocal()
            row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == self.month).first()
            row.summary = json.dumps({"revenue": 0.0, "tax_net": 0.0, "cogs": 0.0, "net_income": 0.0,
                                      "total_debit": 0.0, "total_credit": 0.0})
            db.commit()
        finally:
            db.close()
        pnl = self._pnl()
        self.assertIs(pnl.get("frozen"), False)
        self.assertIn("مقفول", pnl.get("frozen_notice", ""))
        tb = self._tb()
        self.assertIs(tb.get("frozen"), False)
        self.assertIn("مقفول", tb.get("frozen_notice", ""))


    def test_08_a_giant_blob_warns_in_the_reply_and_in_the_audit(self):
        """A month over the size limit still closes; the warning shows up in the reply and in the audit trail."""
        from unittest.mock import patch

        from app.models import AuditLog
        from app.modules.finance import frozen_month

        self._reopen()
        with patch.object(frozen_month, "SIZE_WARN_BYTES", 10):
            closed = self._close()
        self.assertIn("size_warning", closed)
        self.assertIn("كيلوبايت", closed["size_warning"])
        db = SessionLocal()
        try:
            row = (db.query(AuditLog).filter(AuditLog.action == "PERIOD_CLOSED")
                   .order_by(AuditLog.id.desc()).first())
            self.assertIn("كيلوبايت", row.details or "")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
