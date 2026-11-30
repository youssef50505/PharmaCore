"""Drawer names: one name per branch however it is typed. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_regnames_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'regnames.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Register, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RegisterNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(Register).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.branch = r.json()["user"]["branch_id"]

    def add(self, name):
        return self.c.post("/api/registers", json={"name": name, "branch_id": self.branch}, headers=self.h)

    def test_names_are_unique_whatever_the_case_or_spacing(self):
        # TC-REG-01 the same name in another case or with stray spaces is refused
        self.assertEqual(self.add("Counter 2").status_code, 200)
        for dup in ("counter 2", "COUNTER 2", "  Counter   2 "):
            r = self.add(dup)
            self.assertEqual(r.status_code, 409, dup)
            self.assertEqual(r.json()["code"], "register_name_taken")

    def test_over_long_name_is_refused(self):
        # TC-REG-02 the API refuses a name past the 60 characters the field allows
        self.assertEqual(self.add("x" * 61).status_code, 422)

    def test_blank_name_refused(self):
        # TC-REG-03
        r = self.add("   ")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["code"], "register_name_required")

    def test_arabic_names_work(self):
        # TC-REG-04 Arabic names are accepted once and refused the second time
        self.assertEqual(self.add("كاشير ٣").status_code, 200)
        self.assertEqual(self.add("كاشير ٣").status_code, 409)


if __name__ == "__main__":
    unittest.main()
