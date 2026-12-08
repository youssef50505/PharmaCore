"""Request id + error body shape: every error response carries a request_id that
matches the X-Request-ID response header; an inbound X-Request-ID is honored."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rid_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rid.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
from app.core.database import Base, engine  # noqa: E402


class RequestContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)
        cls.c = TestClient(main_mod.app)

    def test_every_response_has_request_id_header(self):
        r = self.c.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers.get("x-request-id"))

    def test_404_body_carries_matching_request_id(self):
        r = self.c.get("/api/no-such-route")
        self.assertEqual(r.status_code, 404)
        body = r.json()
        self.assertEqual(body["detail"], "Not Found")
        self.assertEqual(body["request_id"], r.headers["x-request-id"])

    def test_401_body_carries_matching_request_id(self):
        r = self.c.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["request_id"], r.headers["x-request-id"])

    def test_422_keeps_arabic_detail_and_gains_request_id(self):
        r = self.c.post("/api/auth/login", json={"username": "admin"}, headers={"Accept-Language": "ar"})
        self.assertEqual(r.status_code, 422)
        body = r.json()
        self.assertIsInstance(body["detail"], str)
        self.assertIn("بيانات غير صالحة", body["detail"])
        self.assertTrue(body["errors"])
        self.assertEqual(body["request_id"], r.headers["x-request-id"])

    def test_inbound_request_id_is_honored(self):
        r = self.c.get("/api/health", headers={"X-Request-ID": "support-call-123"})
        self.assertEqual(r.headers["x-request-id"], "support-call-123")

    def test_ids_are_unique_per_request(self):
        a = self.c.get("/api/health")
        b = self.c.get("/api/health")
        self.assertNotEqual(a.headers["x-request-id"], b.headers["x-request-id"])


if __name__ == "__main__":
    unittest.main()
