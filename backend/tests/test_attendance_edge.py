"""Edge cases in attendance: a branchless user on a database with no branches must get
a clean 400, not a 500 crash."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_att_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'att.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.core.security import hash_password  # noqa: E402


class AttendanceEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            # no seed: zero branches, one branchless employee
            db.add(User(username="solo", password_hash=hash_password("solo12345"),
                        full_name_en="Solo", full_name_ar="Solo", role="cashier", branch_id=None))
            db.add(User(username="boss", password_hash=hash_password("boss12345"),
                        full_name_en="Boss", full_name_ar="Boss", role="admin", branch_id=None))
            db.commit()
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.tok = {"Authorization": "Bearer " + cls._login("solo", "solo12345")}
        cls.admin_tok = {"Authorization": "Bearer " + cls._login("boss", "boss12345")}

    @classmethod
    def _login(cls, username, password):
        r = cls.client.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_branchless_non_admin_is_blocked_403(self):
        # owner decision: a branchless non-admin account is blocked with a clear Arabic error
        r = self.client.post("/api/attendance/toggle", headers=self.tok)
        self.assertEqual(r.status_code, 403, r.text)

    def test_toggle_without_any_branch_is_400_not_500(self):
        # admins are not branch-scoped, so this still reaches the toggle's no-branches guard
        r = self.client.post("/api/attendance/toggle", headers=self.admin_tok)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("branch", r.json()["detail"].lower())


if __name__ == "__main__":
    unittest.main()
