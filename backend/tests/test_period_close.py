"""Closing a finished month freezes its expenses, keeps its figures, and reopening needs a reason."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_close_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PeriodCloseTests(unittest.TestCase):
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
        tok = lambda u, p: {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.h, cls.cashier = tok("admin", "admin123"), tok("cashier", "cash123")
        # The seeded demo trades the last 30 days, so last month already holds a month of sales and expenses and
        # a close of it would report the shop's profit, not this test's one expense. The month this file closes is
        # two months back, which the seed never writes into: the expense below is then the whole ledger for it.
        month_end = (clock.today().replace(day=1) - timedelta(days=32)).replace(day=1) - timedelta(days=1)
        cls.month = month_end.strftime("%Y-%m")
        cls.old_day = month_end.replace(day=10).isoformat()

    def exp(self, day, amount=50):
        return self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch, "category": "rent", "description": f"r{amount}{day}", "amount": amount,
            "payment_method": "bank_transfer", "expense_date": day})

    def test_close_freezes_expenses_and_reopen_needs_a_reason(self):
        e = self.exp(self.old_day)
        self.assertEqual(e.status_code, 200, e.text)
        eid = e.json()["id"]
        r = self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={"note": "done"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["summary"]["net_income"], -50.0)
        self.assertEqual(self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={}).status_code, 409)
        # frozen: add, edit (old or new date), delete
        self.assertEqual(self.exp(self.old_day, 60).status_code, 409)
        listed = self.c.get(f"/api/finance/expenses?date_from={self.old_day}&date_to={self.old_day}", headers=self.h).json()
        self.assertIn(eid, [x["id"] for x in (listed if isinstance(listed, list) else listed.get("items", listed.get("expenses", [])))])
        self.assertEqual(self.c.delete(f"/api/finance/expenses/{eid}", headers=self.h).status_code, 409)
        self.assertEqual(self.exp(clock.today().isoformat(), 70).status_code, 200)  # the current month stays open
        self.assertEqual(self.c.get("/api/ledger/periods", headers=self.h).json()[0]["month"], self.month)
        # reopen
        self.assertEqual(self.c.post(f"/api/ledger/periods/{self.month}/reopen", headers=self.h, json={"reason": " "}).status_code, 400)
        self.assertEqual(self.c.post(f"/api/ledger/periods/{self.month}/reopen", headers=self.h, json={"reason": "typo"}).status_code, 200)
        self.assertEqual(self.c.post(f"/api/ledger/periods/{self.month}/reopen", headers=self.h, json={"reason": "again"}).status_code, 404)
        self.assertEqual(self.exp(self.old_day, 61).status_code, 200)
        db = SessionLocal()
        try:
            actions = {a.action for a in db.query(AuditLog).all()}
        finally:
            db.close()
        self.assertTrue({"PERIOD_CLOSED", "PERIOD_REOPENED"} <= actions)

    def test_concurrent_closes_race_to_one_winner_and_one_409(self):
        """Two closes of the same month at the same moment: one wins, the other gets period_already_closed -
        never a 500 from the month primary key."""
        from concurrent.futures import ThreadPoolExecutor

        month = self.month  # the month this file closes, not last month: the seeded demo trades last month
        # make sure the month is open (another test may have closed and reopened it)
        self.c.post(f"/api/ledger/periods/{month}/reopen", headers=self.h, json={"reason": "reset for the race"})
        with ThreadPoolExecutor(max_workers=2) as ex:
            codes = sorted(ex.map(lambda _: self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={}).status_code, range(2)))
        self.assertEqual(codes, [200, 409], codes)
        self.c.post(f"/api/ledger/periods/{month}/reopen", headers=self.h, json={"reason": "leave it open"})

    def test_current_month_cannot_be_closed_and_only_the_owner_closes(self):
        cur = clock.today().strftime("%Y-%m")
        self.assertEqual(self.c.post(f"/api/ledger/periods/{cur}/close", headers=self.h, json={}).status_code, 409)
        self.assertEqual(self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.cashier, json={}).status_code, 403)
        self.assertEqual(self.c.post("/api/ledger/periods/2026-13/close", headers=self.h, json={}).status_code, 400)


    def test_close_refused_while_a_shift_from_the_month_is_still_open(self):
        from datetime import datetime
        from app.models import Shift, User
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            y, m = int(self.month[:4]), int(self.month[5:7])
            db.add(Shift(branch_id=self.branch, opened_by=admin.id, opened_at=datetime(y, m, 12, 8, 0),
                         opening_cash=100.0, status="open"))
            db.commit()
            sid = db.query(Shift).filter(Shift.status == "open").first().id
        finally:
            db.close()
        r = self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={"note": "x"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_close_open_shift")
        self.assertIn(f"#{sid}", r.json()["detail"])
        self.assertTrue(any("\u0600" <= ch <= "\u06ff" for ch in r.json()["detail"]))
        # closing the shift frees the month
        db = SessionLocal()
        try:
            sh = db.get(Shift, sid)
            sh.status = "closed"
            from app.core import clock as _c
            sh.closed_at = _c.now() if hasattr(_c, "now") else datetime.now()
            db.commit()
        finally:
            db.close()
        r = self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={"note": "x"})
        self.assertEqual(r.status_code, 200, r.text)
        # cleanup for the other tests: reopen deletes the close row
        self.c.post(f"/api/ledger/periods/{self.month}/reopen", headers=self.h, json={"reason": "test cleanup"})


if __name__ == "__main__":
    unittest.main()
