"""The cash-expense approval limit is the owner's, not the grant's.

`_enforce_cash_threshold` skipped the limit for any holder of `can_see_expected_cash`, so the capability the owner
hands a shift manager to see the expected drawer amount also meant that person could book any cash expense without
the owner being asked. The exemption is `is_owner` now. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expthr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expthr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExpenseLimitIsTheOwnersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branch_id = db.query(Branch).first().id
            db.add(User(username="grantedmgr", full_name_en="Granted Manager", full_name_ar="مدير بصلاحية",
                        password_hash=hash_password("granted123"), role="pharmacist", branch_id=branch_id,
                        is_active=True, perm_allow='["see_expected_cash", "finance"]'))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "granted": ("grantedmgr", "granted123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"cash_out_approval_threshold": "200"}}).status_code == 200
        db = SessionLocal()
        try:
            cls.branch_id = db.query(Branch).first().id
        finally:
            db.close()
        # cash leaves a drawer, so the manager books from one they hold (#1990)
        r = cls.c.post("/api/shifts/open", json={"branch_id": cls.branch_id, "opening_cash": 0}, headers=cls.h["granted"])
        assert r.status_code == 200, r.text
        cls.granted_drawer = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Expense).delete()
            db.commit()
        finally:
            db.close()

    def post(self, role, amount, description):
        return self.c.post("/api/finance/expenses", headers=self.h[role], json={
            "branch_id": self.branch_id, "category": "other", "description": description,
            "amount": amount, "payment_method": "cash",
            # the owner may book cash against the safe; anyone else must name a drawer they hold
            "shift_id": None if role == "admin" else self.granted_drawer})

    def test_the_grant_is_real(self):
        me = self.c.get("/api/auth/me", headers=self.h["granted"])
        self.assertTrue(me.json()["permissions"].get("see_expected_cash"), me.json()["permissions"])

    def test_a_granted_manager_cannot_book_cash_above_the_limit(self):
        r = self.post("granted", 500, "AC repair")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "expense_cash_over_limit", r.json())
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).count(), 0, "a refused expense leaves no row")
        finally:
            db.close()

    def test_a_granted_manager_still_books_cash_under_the_limit(self):
        self.assertEqual(self.post("granted", 150, "small repair").status_code, 200)

    def test_the_owner_is_never_limited(self):
        self.assertEqual(self.post("admin", 5000, "rent").status_code, 200)


if __name__ == "__main__":
    unittest.main()
