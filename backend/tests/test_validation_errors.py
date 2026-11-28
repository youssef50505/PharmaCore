"""422 answers: a plain Arabic `detail` string plus a structured `errors` list."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_val_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'val.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import format_validation_errors  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ValidationErrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_overlong_login_gets_arabic_string_detail(self):
        r = self.client.post("/api/auth/login", json={"username": "x" * 500, "password": "y"})
        self.assertEqual(r.status_code, 422, r.text)
        body = r.json()
        self.assertIsInstance(body["detail"], str)
        self.assertIn("بيانات غير صالحة", body["detail"])
        self.assertIn("username", body["detail"])
        self.assertEqual(body["errors"][0]["field"], "username")
        self.assertEqual(body["errors"][0]["message"], "القيمة طويلة جدًا")

    def test_missing_field(self):
        r = self.client.post("/api/auth/login", json={"username": "admin"})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["errors"][0]["message"], "هذا الحقل مطلوب")

    def test_unknown_type_falls_back_and_empty_list(self):
        out = format_validation_errors([{"loc": ("body", "a"), "type": "something_new"}])
        self.assertEqual(out["errors"][0]["message"], "قيمة غير صالحة")
        self.assertEqual(format_validation_errors([])["detail"], "بيانات غير صالحة")


if __name__ == "__main__":
    unittest.main()
