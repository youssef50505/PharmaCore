"""#1307: a cash expense that names a drawer must name one the person holds. A pharmacist the owner has given the
finance page cannot lower the cashier's drawer count; their own drawer, and the owner on any drawer, still work.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exp_drawer_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ed.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ExpenseDrawerMembership(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.pharmacist = db.query(User).filter(User.username == "pharmacist").first().id
            cls.branch = db.query(User).filter(User.username == "cashier").first().branch_id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "pharmacist": ("pharmacist", "pharma123")})
        for name in ("Drawer A", "Drawer B"):
            r = cls.c.post("/api/registers", headers=cls.h["admin"], json={"branch_id": cls.branch, "name": name})
            assert r.status_code == 200, r.text
        regs = cls.c.get("/api/registers", headers=cls.h["admin"], params={"branch_id": cls.branch}).json()
        assert len(regs) >= 2, regs
        a = cls.c.post("/api/shifts/open", headers=cls.h["cashier"], json={"branch_id": cls.branch, "register_id": regs[0]["id"], "opening_cash": 100})
        b = cls.c.post("/api/shifts/open", headers=cls.h["pharmacist"], json={"branch_id": cls.branch, "register_id": regs[1]["id"], "opening_cash": 100})
        assert a.status_code == 200 and b.status_code == 200, (a.text, b.text)
        cls.cashier_shift, cls.pharmacist_shift = a.json()["id"], b.json()["id"]
        g = cls.c.put(f"/api/users/{cls.pharmacist}/permissions", headers=cls.h["admin"], json={"allow": ["finance"], "deny": []})
        assert g.status_code == 200, g.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def expected(self, sid):
        db = SessionLocal()
        try:
            from app.modules.pos.shift_read_model import shift_figures
            return shift_figures(db, db.get(Shift, sid))["expected_cash"]
        finally:
            db.close()

    def post(self, who, shift_id):
        return self.c.post("/api/finance/expenses", headers=self.h[who], json={
            "branch_id": self.branch, "category": "other", "description": "probe tag", "amount": 30, "payment_method": "cash", "shift_id": shift_id})

    def test_a_someone_else_cannot_spend_from_the_cashiers_drawer(self):
        before = self.expected(self.cashier_shift)
        self.assertEqual(before, 100.0)
        db = SessionLocal()
        try:
            rows_before = db.query(Expense).count()
        finally:
            db.close()
        r = self.post("pharmacist", self.cashier_shift)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "expense_not_your_drawer")
        self.assertIn("Open a shift on your own drawer", r.json()["detail"])
        self.assertEqual(self.expected(self.cashier_shift), 100.0)  # the cashier's expected cash did not move
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).count(), rows_before)
        finally:
            db.close()

    def test_b_their_own_drawer_still_works(self):
        before = self.expected(self.pharmacist_shift)
        r = self.post("pharmacist", self.pharmacist_shift)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.expected(self.pharmacist_shift), round(before - 30.0, 2))

    def test_c_the_owner_may_record_on_any_drawer(self):
        r = self.post("admin", self.cashier_shift)
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
