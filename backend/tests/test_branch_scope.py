"""Branch-scoped permissions: non-owner staff only see/act on their own branch. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchscope_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BranchScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.maadi = db.query(User).filter(User.username == "inventory").first().branch_id
            cls.main = db.query(User).filter(User.username == "admin").first().branch_id
            cls.med = db.query(Medicine).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "inventory": ("inventory", "inv123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_dashboard_other_branch_forbidden_for_staff(self):
        r = self.c.get(f"/api/dashboard/summary?branch_id={self.main}", headers=self.h["inventory"])
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.get("/api/dashboard/summary", headers=self.h["inventory"]).status_code, 200)

    def test_owner_can_pick_any_branch_on_dashboard(self):
        a = self.c.get(f"/api/dashboard/summary?branch_id={self.main}", headers=self.h["admin"])
        b = self.c.get(f"/api/dashboard/summary?branch_id={self.maadi}", headers=self.h["admin"])
        self.assertEqual(a.status_code, 200)
        self.assertEqual(b.status_code, 200)

    def test_sales_list_scoped_for_staff(self):
        self.assertEqual(self.c.get(f"/api/sales?branch_id={self.main}", headers=self.h["inventory"]).status_code, 403)
        rows_all = self.c.get("/api/sales", headers=self.h["inventory"]).json()
        self.assertTrue(all(s["branch_id"] == self.maadi for s in rows_all))

    def test_transfers_list_only_own_branch_for_staff(self):
        db = SessionLocal()
        try:
            third = db.query(Branch).filter(Branch.id.notin_([self.main, self.maadi])).first().id
            med = db.query(Medicine).first().id
        finally:
            db.close()
        mk = self.c.post("/api/branches/transfers", headers=self.h["admin"],
                         json={"from_branch_id": self.main, "to_branch_id": third, "medicine_id": med, "quantity": 1})
        self.assertEqual(mk.status_code, 200, mk.text)
        admin_rows = self.c.get("/api/branches/transfers", headers=self.h["admin"]).json()
        self.assertTrue(any(self.maadi not in (t["from_branch_id"], t["to_branch_id"]) for t in admin_rows))
        rows = self.c.get("/api/branches/transfers", headers=self.h["inventory"]).json()
        for t in rows:
            self.assertIn(self.maadi, (t["from_branch_id"], t["to_branch_id"]))

    def test_staff_transfers_across_branches_blocked_both_ways(self):
        for f, to in ((self.main, self.maadi), (self.maadi, self.main)):
            r = self.c.post("/api/branches/transfers", headers=self.h["inventory"],
                            json={"from_branch_id": f, "to_branch_id": to, "medicine_id": self.med, "quantity": 1})
            self.assertEqual(r.status_code, 403, r.text)


if __name__ == "__main__":
    unittest.main()
