"""An unhandled exception answers the JSON 500 from inside the request-id, CORS and security layers:
the body carries the caller's request_id, and a browser on another origin can read it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_500_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'e500.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


def _boom():
    raise ValueError("boom")


class Unhandled500EnvelopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A throwaway route, removed again so the one-process suite never sees an unauthenticated endpoint.
        app.add_api_route("/api/_test_boom_500", _boom, methods=["GET"])
        cls._route = app.router.routes[-1]

    @classmethod
    def tearDownClass(cls):
        app.router.routes.remove(cls._route)

    def test_500_keeps_request_id_cors_and_security_headers(self):
        with TestClient(app, raise_server_exceptions=False) as client:
            r = client.get("/api/_test_boom_500", headers={"Origin": "http://localhost:5173", "X-Request-ID": "rid-500-test"})
        self.assertEqual(r.status_code, 500)
        body = r.json()
        self.assertEqual(body["code"], "internal_error")
        self.assertEqual(body["request_id"], "rid-500-test")
        self.assertEqual(r.headers["x-request-id"], "rid-500-test")
        self.assertEqual(r.headers["access-control-allow-origin"], "http://localhost:5173")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertNotIn("boom", r.text)  # no internals leak

    def test_500_text_is_correct_arabic(self):
        with TestClient(app, raise_server_exceptions=False) as client:
            r = client.get("/api/_test_boom_500")
        self.assertIn("حصل خطأ", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
