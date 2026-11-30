"""Health endpoint: 200 with a real DB ping; 503 when the database is unreachable.

Isolated temporary SQLite database, same pattern as the other backend tests.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_health_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'health.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
from app.core.database import Base, engine  # noqa: E402


class HealthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)
        cls.client = TestClient(main_mod.app)

    def test_health_ok(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["database"], "ok")

    def test_health_reports_the_real_app_version(self):
        # The system string used to be hard-coded ("v1.0.1" while shipping 2.x); it must follow app.version.
        body = self.client.get("/api/health").json()
        self.assertEqual(body["system"], f"PharmaCore v{main_mod.app.version}")

    def test_health_db_failure_returns_503(self):
        class _Boom:
            def execute(self, *a, **k):
                raise RuntimeError("db down")

            def close(self):
                pass

        original = main_mod.SessionLocal
        main_mod.SessionLocal = lambda: _Boom()
        try:
            r = self.client.get("/api/health")
        finally:
            main_mod.SessionLocal = original
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["status"], "degraded")


if __name__ == "__main__":
    unittest.main()
