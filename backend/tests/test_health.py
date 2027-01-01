"""Health endpoint: 200 with a real DB ping; 503 when the database is unreachable.

Isolated temporary SQLite database, same pattern as the other backend tests.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_health_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'health.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.main as main_mod  # noqa: E402
from app.core import database as database_state  # noqa: E402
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

    def test_health_exposes_the_version_as_its_own_field(self):
        # `system` is a sentence; a client comparing builds must not have to parse it (#2315 follow-up).
        r = self.client.get("/api/health")  # no auth: the endpoint stays open like the rest of the body
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["version"], main_mod.app.version)
        self.assertEqual(body["system"], f"PharmaCore v{body['version']}")  # the two cannot drift

    def test_the_degraded_answer_carries_the_version_too(self):
        class _Boom:
            def execute(self, *a, **k):
                raise RuntimeError("db down")

            def close(self):
                pass

        original = database_state.SessionLocal
        database_state.SessionLocal = lambda: _Boom()
        try:
            r = self.client.get("/api/health")
        finally:
            database_state.SessionLocal = original
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["version"], main_mod.app.version)

    def test_health_db_failure_returns_503(self):
        class _Boom:
            def execute(self, *a, **k):
                raise RuntimeError("db down")

            def close(self):
                pass

        original = database_state.SessionLocal
        database_state.SessionLocal = lambda: _Boom()
        try:
            r = self.client.get("/api/health")
        finally:
            database_state.SessionLocal = original
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r.json()["status"], "degraded")


class JsonLoggingHealthTest(unittest.TestCase):
    """JSON logs are documented for Loki/Datadog; the request path must still answer.

    This is the regression that shipped once: FastAPI 0.165's telemetry middleware calls
    opentelemetry._logs.get_logger(name, version, provider) positionally, and opentelemetry-api 1.46 made those
    keyword-only, so with that version installed every request answered 500. The pin in requirements.txt is what
    keeps it working, and this test fails if the pin is raised without checking.
    """

    def test_health_answers_200_with_json_logs(self):
        code = (
            "import os, tempfile\n"
            "d = tempfile.mkdtemp()\n"
            "os.environ['DATABASE_URL'] = 'sqlite:///' + d + '/t.db'\n"
            "from fastapi.testclient import TestClient\n"
            "import app.main as m\n"
            "c = TestClient(m.app, raise_server_exceptions=False)\n"
            "r = c.get('/api/health')\n"
            "print('HEALTH', r.status_code)\n"
        )
        env = dict(os.environ, PHARMACORE_LOG_FORMAT="json", PHARMACORE_DEMO_DATA="0")
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(Path(__file__).resolve().parent.parent),
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
        self.assertIn("HEALTH 200", proc.stdout, proc.stdout[-1500:] + proc.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
