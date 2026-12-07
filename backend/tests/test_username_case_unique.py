"""Creating a user whose name differs only by letter case from an existing one is refused."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ucase_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'uc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class UsernameCaseTests(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def body(self, name):
        return {"username": name, "password": "longenough1", "full_name_en": "X", "full_name_ar": "س", "role": "pharmacist",
                "branch_id": 1, "salary": 5000}  # a staff account carries a written salary (1868)

    def test_case_variant_refused_new_name_accepted(self):
        for name in ("Admin", "ADMIN", "admin"):
            r = self.c.post("/api/users", headers=self.h, json=self.body(name))
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["code"], "username_taken")
        r = self.c.post("/api/users", headers=self.h, json=self.body("Sara"))
        self.assertIn(r.status_code, (200, 201), r.text)
        r = self.c.post("/api/users", headers=self.h, json=self.body("sARA"))
        self.assertEqual(r.status_code, 400, r.text)


if __name__ == "__main__":
    unittest.main()
