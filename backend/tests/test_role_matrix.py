"""Role/permission matrix endpoint (read-only, admin only)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_matrix_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'matrix.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402


class RoleMatrixTests(unittest.TestCase):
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
        cls.h = {}
        for k, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[k] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_matrix_shape_and_roles(self):
        r = self.c.get("/api/security/role-matrix", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn("pages", data)
        self.assertIn("capabilities", data)
        roles = data["roles"]
        for role in ("admin", "pharmacist", "assistant", "delivery"):
            self.assertIn(role, roles)
        admin = roles["admin"]
        self.assertIn("security", admin["pages"])
        self.assertTrue(admin["see_profit"])
        self.assertTrue(admin["manage_staff"])
        # delivery sees only dashboard + hours
        self.assertEqual(sorted(roles["delivery"]["pages"]), ["dashboard", "hours"])
        self.assertFalse(roles["delivery"]["finance"])
        # assistant cannot see profit by default
        self.assertFalse(roles["assistant"]["see_profit"])

    def test_matrix_admin_only(self):
        r = self.c.get("/api/security/role-matrix", headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 403)
        r = self.c.get("/api/security/role-matrix")
        self.assertIn(r.status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
