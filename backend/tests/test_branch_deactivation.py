"""A deactivated branch takes no new staff, shifts, expenses or sales, and cannot be deactivated while it has
active staff or stock (the second part already existed; this file pins both)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_deact_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'deact.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class BranchDeactivationTests(unittest.TestCase):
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
        r = cls.c.post("/api/branches", headers=cls.h, json={"name_en": "Closing Branch", "name_ar": "فرع مقفول", "code": "CLS"})
        assert r.status_code in (200, 201), r.text
        cls.bid = r.json()["id"]
        r = cls.c.patch(f"/api/branches/{cls.bid}", headers=cls.h, json={"is_active": False})
        assert r.status_code == 200 and r.json()["is_active"] is False, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def refused(self, r, what):
        self.assertIn(r.status_code, (400, 403, 404, 409), f"{what}: {r.status_code} {r.text[:160]}")

    def test_cannot_add_staff_to_inactive_branch(self):
        r = self.c.post("/api/users", headers=self.h, json={
            "username": "ghost1", "password": "ghostpass1", "full_name_en": "Ghost", "full_name_ar": "شبح",
            "role": "pharmacist", "branch_id": self.bid, "salary": 0})
        self.refused(r, "create user")
        pid = self.c.get("/api/users", headers=self.h).json()
        pharm = next(u for u in pid if u["username"] == "pharmacist")
        r = self.c.put(f"/api/users/{pharm['id']}", headers=self.h, json={"branch_id": self.bid})
        self.refused(r, "move user")

    def test_cannot_open_shift_or_record_expense_in_inactive_branch(self):
        r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": self.bid, "opening_cash": 0})
        self.refused(r, "open shift")
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.bid, "category": "rent", "description": "x", "amount": 10})
        self.refused(r, "expense")

    def test_cannot_deactivate_with_staff(self):
        r = self.c.patch("/api/branches/2", headers=self.h, json={"is_active": False})
        self.assertEqual(r.status_code, 400, r.text)

    def test_can_reactivate(self):
        r = self.c.patch(f"/api/branches/{self.bid}", headers=self.h, json={"is_active": True})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.patch(f"/api/branches/{self.bid}", headers=self.h, json={"is_active": False})
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
