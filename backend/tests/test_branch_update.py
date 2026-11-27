"""Edit / deactivate a branch: owner only, with safety checks. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchupd_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bu.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch  # noqa: E402
from app.seed import seed_database  # noqa: E402


class BranchUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.main = db.query(Branch).filter(Branch.is_main == True).first().id
            cls.maadi = db.query(Branch).filter(Branch.code != "x", Branch.is_main == False).order_by(Branch.id).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "inventory": ("inventory", "inv123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def patch(self, bid, body, role="admin"):
        return self.c.patch(f"/api/branches/{bid}", json=body, headers=self.h[role])

    def new_branch(self, code):
        r = self.c.post("/api/branches", headers=self.h["admin"], json={"name_en": "Temp", "name_ar": "مؤقت", "code": code})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_owner_edits_fields_and_it_is_audited(self):
        bid = self.new_branch("BR-EDIT-1")
        r = self.patch(bid, {"phone": "0100", "manager_name": "منى"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["changed"], ["manager_name", "phone"])
        row = [b for b in self.c.get("/api/branches", headers=self.h["admin"]).json() if b["id"] == bid][0]
        self.assertEqual(row["phone"], "0100")
        db = SessionLocal()
        try:
            self.assertTrue(db.query(AuditLog).filter(AuditLog.action == "BRANCH_UPDATED", AuditLog.entity_id == str(bid)).count() >= 1)
        finally:
            db.close()

    def test_staff_cannot_edit(self):
        self.assertEqual(self.patch(self.maadi, {"phone": "1"}, role="inventory").status_code, 403)

    def test_duplicate_code_rejected_own_code_ok(self):
        a, b = self.new_branch("BR-DUP-A"), self.new_branch("BR-DUP-B")
        self.assertEqual(self.patch(b, {"code": "BR-DUP-A"}).status_code, 400)
        self.assertEqual(self.patch(a, {"code": "BR-DUP-A"}).status_code, 200)

    def test_unknown_branch_404(self):
        self.assertEqual(self.patch(99999, {"phone": "1"}).status_code, 404)

    def test_cannot_deactivate_main(self):
        self.assertEqual(self.patch(self.main, {"is_active": False}).status_code, 400)

    def test_cannot_deactivate_branch_with_staff_or_stock(self):
        self.assertEqual(self.patch(self.maadi, {"is_active": False}).status_code, 400)

    def test_empty_branch_deactivates_and_reactivates(self):
        bid = self.new_branch("BR-EMPTY-1")
        self.assertEqual(self.patch(bid, {"is_active": False}).json()["is_active"], False)
        self.assertEqual(self.patch(bid, {"is_active": True}).json()["is_active"], True)

    def test_blank_name_rejected(self):
        self.assertEqual(self.patch(self.main, {"name_en": ""}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
