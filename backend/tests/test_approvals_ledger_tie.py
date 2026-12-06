"""Approvals and the books. A cash-out above the owner's threshold waits for approval and the ledger must not know about
it until the owner approves; a rejected one never reaches it. Creating a salary advance records the loan, its schedule
and its own money movement (Dr 1300 employee advances, Cr the drawer) but adds no expense: it is repaid by lowering the
payroll net, and the salary expense of the month is the payroll run's. Deltas on the trial balance for the day,
hand-computed. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_approvals_tie_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'at.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ApprovalsLedgerTie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.cashier = db.query(User).filter(User.username == "cashier").first().id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, who, method, path, body=None):
        r = self.c.request(method, path, json=body, headers=self.h[who])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def tb(self):
        day = clock.today().isoformat()
        return {a["code"]: a["balance"] for a in self.call("admin", "GET", f"/api/ledger/trial-balance?date_from={day}&date_to={day}")["accounts"]}

    @staticmethod
    def moved(a, b):
        return {k: round(b.get(k, 0.0) - a.get(k, 0.0), 2) for k in set(a) | set(b) if round(b.get(k, 0.0) - a.get(k, 0.0), 2)}

    def test_a_pending_waits_approved_posts_once_rejected_never(self):
        self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": "200"}})
        sid = self.call("shift", "POST", "/api/shifts/open", {"opening_cash": 1000})["id"]
        base = f"/api/shifts/{sid}/cash-out"
        t0 = self.tb()

        big = self.call("shift", "POST", base, {"category": "maintenance", "description": "AC repair", "amount": 500})
        self.assertTrue(big["pending"])
        t1 = self.tb()
        self.assertEqual(self.moved(t0, t1), {}, "a pending cash-out reached the ledger")

        self.call("admin", "POST", f"/api/cash-out-requests/{big['request_id']}/approve")
        t2 = self.tb()
        moved = self.moved(t1, t2)
        # 500.00 leaves the cash account and lands on one expense account, nothing else moves
        self.assertEqual(sorted(moved.values()), [-500.0, 500.0])
        self.assertEqual(moved["1000"], -500.0)

        nope = self.call("shift", "POST", base, {"category": "maintenance", "description": "Too much", "amount": 700})
        self.assertTrue(nope["pending"])
        self.call("admin", "POST", f"/api/cash-out-requests/{nope['request_id']}/reject", {"note": "No receipt"})
        self.assertEqual(self.moved(t2, self.tb()), {}, "a rejected cash-out reached the ledger")

    def test_b_creating_an_advance_moves_the_money_but_adds_no_expense(self):
        t0 = self.tb()
        pl0 = self.call("admin", "GET", f"/api/reports/profit-loss?month={clock.today().strftime('%Y-%m')}")["total_expenses"]
        r = self.c.post("/api/advances", headers=self.h["admin"], json={"user_id": self.cashier, "amount": 300.0,
                                                                         "advance_date": clock.today().isoformat(), "installments": 3})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([i["amount"] for i in r.json()["schedule"]], [100.0, 100.0, 100.0])
        # 300.00 leaves the drawer into the employee's advance balance, and nothing else moves
        self.assertEqual(self.moved(t0, self.tb()), {"1300": 300.0, "1000": -300.0})
        pl1 = self.call("admin", "GET", f"/api/reports/profit-loss?month={clock.today().strftime('%Y-%m')}")["total_expenses"]
        self.assertEqual(pl1, pl0)


if __name__ == "__main__":
    unittest.main()
