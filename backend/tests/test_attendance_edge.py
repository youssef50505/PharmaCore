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

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402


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
            db.commit()
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "solo", "password": "solo12345"})
        assert r.status_code == 200, r.text
        cls.tok = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_toggle_without_any_branch_is_400_not_500(self):
        r = self.client.post("/api/attendance/toggle", headers=self.tok)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("branch", r.json()["detail"].lower())


if __name__ == "__main__":
    unittest.main()
