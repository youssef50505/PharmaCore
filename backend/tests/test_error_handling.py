"""Consistent API errors: unhandled exceptions return JSON (not plain text), and the
login schema bounds its inputs."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_err_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'err.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app, unhandled_exception_handler  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ErrorHandlingTests(unittest.TestCase):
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

    def test_unhandled_exception_returns_json_500(self):
        class _Req:
            method = "GET"

            class url:
                path = "/api/x"

        resp = asyncio.run(unhandled_exception_handler(_Req(), Exception("boom")))
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.media_type, "application/json")
        self.assertIn(b"Internal server error", resp.body)
        self.assertNotIn(b"boom", resp.body)  # internals never leak to the client

    def test_unknown_path_is_json_404(self):
        r = self.client.get("/api/no-such-endpoint")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.headers["content-type"], "application/json")

    def test_login_rejects_overlong_inputs_with_422(self):
        r = self.client.post("/api/auth/login", json={"username": "x" * 500, "password": "y"})
        self.assertEqual(r.status_code, 422, r.text)
        r = self.client.post("/api/auth/login", json={"username": "admin", "password": "y" * 500})
        self.assertEqual(r.status_code, 422, r.text)

    def test_unknown_username_is_a_plain_401(self):
        r = self.client.post("/api/auth/login", json={"username": "no_such_user", "password": "whatever123"})
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(r.json()["detail"], "Invalid username or password.")


if __name__ == "__main__":
    unittest.main()
