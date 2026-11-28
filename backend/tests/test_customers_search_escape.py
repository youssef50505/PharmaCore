"""Customer search: % and _ are literal, Arabic-Indic digits find ASCII phone numbers."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custsrch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(Customer(name_en="Per cent 50%", name_ar="", phone="01055500001", address=""))
            db.add(Customer(name_en="Per cent 500", name_ar="", phone="01055500002", address=""))
            db.add(Customer(name_en="Under_score", name_ar="", phone="01055500003", address=""))
            db.add(Customer(name_en="UnderXscore", name_ar="", phone="01055500004", address=""))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def names(self, q):
        r = self.c.get("/api/customers", params={"search": q}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return sorted(x["name_en"] for x in r.json())

    def test_percent_literal(self):
        self.assertEqual(self.names("50%"), ["Per cent 50%"])

    def test_underscore_literal(self):
        self.assertEqual(self.names("er_score"), ["Under_score"])

    def test_arabic_indic_phone(self):
        self.assertEqual(self.names("٠١٠٥٥٥٠٠٠٠٣"), ["Under_score"])

    def test_blank_means_all(self):
        self.assertGreaterEqual(len(self.names("   ")), 4)


if __name__ == "__main__":
    unittest.main()
