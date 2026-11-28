"""Double-click / retry on owner-side money actions creates one row, not two (no schema change)."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.shared import dedupe
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, EmployeeAdvance, Expense  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def count(model, *conds):
    db = SessionLocal()
    try:
        return db.query(model).filter(*conds).count()
    finally:
        db.close()


class DoubleSubmitTests(unittest.TestCase):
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
        cls.h = login(cls.c, "admin", "admin123")

    def burst(self, fn, n=6):
        out = []

        def go():
            out.append(fn())

        ts = [threading.Thread(target=go) for _ in range(n)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        return out

    def test_advance_burst_makes_one(self):
        body = {"user_id": 2, "amount": 777, "advance_date": "2026-11-01", "installments": 3, "note": "burst"}
        res = self.burst(lambda: self.c.post("/api/advances", headers=self.h, json=body))
        self.assertTrue(all(r.status_code == 200 for r in res), [r.text for r in res])
        self.assertEqual(len({r.json()["id"] for r in res}), 1)
        self.assertEqual(count(EmployeeAdvance, EmployeeAdvance.note == "burst"), 1)
        self.assertEqual(count(AuditLog, AuditLog.action == "ADVANCE_CREATED", AuditLog.entity_id == str(res[0].json()["id"])), 1)

    def test_advance_different_amount_is_a_new_advance(self):
        b = {"user_id": 2, "amount": 100, "advance_date": "2026-11-01", "installments": 1, "note": "diff"}
        a = self.c.post("/api/advances", headers=self.h, json=b).json()["id"]
        c2 = self.c.post("/api/advances", headers=self.h, json={**b, "amount": 101}).json()["id"]
        self.assertNotEqual(a, c2)

    def test_advance_after_window_is_allowed(self):
        b = {"user_id": 2, "amount": 55, "advance_date": "2026-11-01", "installments": 1, "note": "later"}
        a = self.c.post("/api/advances", headers=self.h, json=b).json()["id"]
        old = dedupe.DUP_WINDOW_SECONDS
        dedupe.DUP_WINDOW_SECONDS = 0
        try:
            c2 = self.c.post("/api/advances", headers=self.h, json=b).json()["id"]
        finally:
            dedupe.DUP_WINDOW_SECONDS = old
        self.assertNotEqual(a, c2)

    def test_expense_burst_makes_one(self):
        body = {"branch_id": 1, "category": "rent", "description": "burst expense", "amount": 321.5}
        res = self.burst(lambda: self.c.post("/api/finance/expenses", headers=self.h, json=body))
        self.assertTrue(all(r.status_code == 200 for r in res), [r.text for r in res])
        self.assertEqual(len({r.json()["id"] for r in res}), 1)
        self.assertEqual(count(Expense, Expense.description == "burst expense"), 1)

    def test_cash_out_burst_makes_one_and_close_twice_is_ok(self):
        r = self.c.post("/api/shifts/open", headers=self.h, json={"opening_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        body = {"category": "utilities", "description": "burst electricity", "amount": 40, "reference_no": "R-1"}
        res = self.burst(lambda: self.c.post(f"/api/shifts/{sid}/cash-out", headers=self.h, json=body))
        self.assertTrue(all(x.status_code == 200 for x in res), [x.text for x in res])
        self.assertEqual(len({x.json()["id"] for x in res}), 1)
        self.assertEqual(count(Expense, Expense.description == "burst electricity"), 1)
        close = {"counted_cash": 460}
        res = self.burst(lambda: self.c.post(f"/api/shifts/{sid}/close", headers=self.h, json=close), n=4)
        self.assertTrue(all(x.status_code == 200 for x in res), [x.text for x in res])
        self.assertEqual(count(AuditLog, AuditLog.action == "SHIFT_CLOSED", AuditLog.entity_id == str(sid)), 1)

    def test_close_again_with_other_count_is_still_refused(self):
        r = self.c.post("/api/shifts/open", headers=self.h, json={"opening_cash": 100})
        sid = r.json()["id"]
        self.assertEqual(self.c.post(f"/api/shifts/{sid}/close", headers=self.h, json={"counted_cash": 100}).status_code, 200)
        self.assertEqual(self.c.post(f"/api/shifts/{sid}/close", headers=self.h, json={"counted_cash": 90}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
