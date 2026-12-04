"""Editing a branch: a name of only spaces is refused (422) and the stored name is unchanged; a padded name is stored trimmed (D62)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchblank_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'branchblank.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BranchBlankNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            b = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
            cls.main, cls.name_en, cls.name_ar = b.id, b.name_en, b.name_ar
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def stored(self):
        db = SessionLocal()
        try:
            b = db.get(Branch, self.main)
            return b.name_en, b.name_ar
        finally:
            db.close()

    def test_blank_names_are_refused(self):
        for field in ("name_en", "name_ar"):
            r = self.c.patch(f"/api/branches/{self.main}", json={field: "   "}, headers=self.h)
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")
        self.assertEqual(self.stored(), (self.name_en, self.name_ar))

    def test_padded_name_is_stored_trimmed(self):
        r = self.c.patch(f"/api/branches/{self.main}", json={"name_en": "  Main Branch  "}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stored()[0], "Main Branch")


if __name__ == "__main__":
    unittest.main()
