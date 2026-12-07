"""Finance expense edits keep drawer money consistent: a cash expense of a closed shift is frozen,
a PUT without a date checks the limit on the expense's own day, a branch change re-tags the drawer. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finshift_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class FinanceExpenseShiftIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch = db.query(User).filter(User.username == "shift").first().branch_id
            cls.uid = db.query(User).filter(User.username == "shift").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            cls.h[role] = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.c.put("/api/settings", json={"settings": {"cash_out_approval_threshold": "200"}}, headers=cls.h["admin"])
        r = cls.c.put(f"/api/users/{cls.uid}/permissions", json={"allow": ["finance"], "deny": []}, headers=cls.h["admin"])
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Expense).delete()
            for s in db.query(Shift).filter(Shift.status == "open").all():
                s.status = "closed"
                s.closed_at = clock.now()
            db.commit()
        finally:
            db.close()

    def body(self, amount=50, method="cash", **kw):
        return {"branch_id": self.branch, "category": "other", "description": "x", "amount": amount, "payment_method": method, **kw}

    def etag(self, eid):
        rows = self.c.get("/api/finance/expenses", headers=self.h["admin"]).json()["expenses"]
        return next(e["etag"] for e in rows if e["id"] == eid)

    def open_and_close_shift_with_expense(self):
        sid = self.c.post("/api/shifts/open", json={"opening_cash": 1000}, headers=self.h["shift"]).json()["id"]
        r = self.c.post("/api/finance/expenses", headers=self.h["admin"], json=self.body(50, shift_id=sid))
        self.assertEqual(r.status_code, 200, r.text)
        eid = r.json()["id"]
        cl = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 950, "difference_reason": "n"}, headers=self.h["shift"])
        self.assertEqual(cl.status_code, 200, cl.text)
        return sid, eid

    def test_closed_shift_cash_expense_cannot_be_edited_or_deleted(self):
        sid, eid = self.open_and_close_shift_with_expense()
        r = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)},
                       json=self.body(80, shift_id=sid))
        self.assertEqual(r.status_code, 409, r.text)
        r = self.c.delete(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)})
        self.assertEqual(r.status_code, 409, r.text)

    def test_put_without_date_checks_limit_on_the_expense_own_day(self):
        old = (clock.today() - timedelta(days=10)).isoformat()
        db = SessionLocal()
        try:
            e = Expense(branch_id=self.branch, category="other", description="old", amount=150, payment_method="cash",
                        expense_date=clock.today() - timedelta(days=10), recorded_by=self.uid)
            db.add(e)
            db.add(Expense(branch_id=self.branch, category="other", description="today", amount=150, payment_method="cash",
                           expense_date=clock.today(), recorded_by=self.uid))
            db.commit()
            eid = e.id
        finally:
            db.close()
        # the old row stays on its day (150 + 150 > 200 is NOT reached on that day: only the row itself is there)
        # a cash expense names the drawer it left: the shift holder's own
        sid = self.c.post("/api/shifts/open", json={"opening_cash": 1000}, headers=self.h["shift"]).json()["id"]
        payload = self.body(190, shift_id=sid)
        r = self.c.put(f"/api/finance/expenses/{eid}", headers=self.h["shift"], json=payload)
        self.assertEqual(r.status_code, 200, r.text)  # 190 <= 200 on its own day, today's 150 must not count
        self.assertEqual(old, next(e["expense_date"] for e in self.c.get("/api/finance/expenses?days=30", headers=self.h["admin"]).json()["expenses"] if e["id"] == eid))

    def test_branch_change_drops_old_shift_tag(self):
        db = SessionLocal()
        try:
            other = Branch(name_en="B2", name_ar="ب2", code="B2", is_active=True)
            db.add(other)
            db.commit()
            other_id = other.id
        finally:
            db.close()
        sid = self.c.post("/api/shifts/open", json={"opening_cash": 1000}, headers=self.h["shift"]).json()["id"]
        eid = self.c.post("/api/finance/expenses", headers=self.h["admin"], json=self.body(50, shift_id=sid)).json()["id"]
        r = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)},
                       json=self.body(50, branch_id=other_id, shift_id=sid))
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            e = db.get(Expense, eid)
            self.assertTrue(e.shift_id is None or db.get(Shift, e.shift_id).branch_id == e.branch_id)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
