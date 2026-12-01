"""The closed-shift freeze of #584 must also cover UNTAGGED cash rows: the drawer read model
(shift_read_model.drawer_condition) counts shift_id NULL rows by branch and window, so a bank expense
flipped to cash after its shift closed (or a legacy untagged cash row inside a closed window) changes a
closed shift's figures the same way a tagged row would. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finuntag_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class FinanceExpenseUntaggedShiftFreezeTests(unittest.TestCase):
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

    def open_shift(self):
        return self.c.post("/api/shifts/open", json={"opening_cash": 1000}, headers=self.h["shift"]).json()["id"]

    def close_shift(self, sid, counted=1000):
        cl = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": counted, "difference_reason": "n"}, headers=self.h["shift"])
        self.assertEqual(cl.status_code, 200, cl.text)

    def test_flip_bank_to_cash_after_shift_close_is_refused(self):
        sid = self.open_shift()
        r = self.c.post("/api/finance/expenses", headers=self.h["admin"], json=self.body(50, "bank_transfer"))
        self.assertEqual(r.status_code, 200, r.text)
        eid = r.json()["id"]
        self.close_shift(sid)
        # The row was recorded inside the closed shift's window; making it cash now would move closed-drawer money.
        r = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)},
                       json=self.body(50, "cash"))
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json().get("code"), "expense_shift_closed", r.text)

    def test_untagged_cash_row_in_closed_window_cannot_be_edited_or_deleted(self):
        sid = self.open_shift()
        db = SessionLocal()
        try:
            e = Expense(branch_id=self.branch, category="other", description="legacy", amount=60, payment_method="cash",
                        expense_date=clock.today(), recorded_by=self.uid, shift_id=None, created_at=clock.now())
            db.add(e)
            db.commit()
            eid = e.id
        finally:
            db.close()
        self.close_shift(sid, counted=940)
        r = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)},
                       json=self.body(80, "cash"))
        self.assertEqual(r.status_code, 409, r.text)
        r = self.c.delete(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)})
        self.assertEqual(r.status_code, 409, r.text)

    def test_flip_bank_to_cash_while_shift_still_open_is_allowed(self):
        sid = self.open_shift()
        r = self.c.post("/api/finance/expenses", headers=self.h["admin"], json=self.body(50, "bank_transfer"))
        eid = r.json()["id"]
        r = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)},
                       json=self.body(50, "cash"))
        self.assertEqual(r.status_code, 200, r.text)  # control: the drawer is open, the money moves live

    def test_bank_expense_of_closed_shift_staying_bank_is_editable(self):
        sid = self.open_shift()
        r = self.c.post("/api/finance/expenses", headers=self.h["admin"], json=self.body(50, "bank_transfer"))
        eid = r.json()["id"]
        self.close_shift(sid)
        r = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], "If-Match": self.etag(eid)},
                       json=self.body(70, "bank_transfer"))
        self.assertEqual(r.status_code, 200, r.text)  # control: non-cash money never touched the drawer


if __name__ == "__main__":
    unittest.main()
