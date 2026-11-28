"""Production readiness of the API surface: slow-request logging, export rate/concurrency
guard (429 + Retry-After, 409 when one is running), and OpenAPI error-response accuracy."""
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_prd_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'prd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import requestctx  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ProductionReadinessTests(unittest.TestCase):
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

    def setUp(self):
        export_guard.reset()

    def tearDown(self):
        export_guard.reset()

    def test_slow_request_is_logged_as_warning_with_rid(self):
        old = requestctx.SLOW_MS
        requestctx.SLOW_MS = 0  # everything is "slow": proves the threshold path fires
        try:
            with self.assertLogs("pharmacore", level="WARNING") as cm:
                r = self.c.get("/api/users?limit=1", headers=self.h)
                self.assertEqual(r.status_code, 200, r.text)
        finally:
            requestctx.SLOW_MS = old
        slow = [line for line in cm.output if "slow request" in line]
        self.assertEqual(len(slow), 1, cm.output)
        self.assertIn("rid=", slow[0])
        self.assertIn(r.headers["x-request-id"], slow[0], "the log line must carry the same request id as the response header")

    def test_fast_request_stays_info(self):
        with self.assertLogs("pharmacore", level="INFO") as cm:
            r = self.c.get("/api/users?limit=1", headers=self.h)
            self.assertEqual(r.status_code, 200, r.text)
        slow = [line for line in cm.output if "slow request" in line]
        self.assertEqual(slow, [], cm.output)

    def test_export_guard_burst_limit_429_with_retry_after(self):
        # legit quick sequences (repeat exports, CSV then XLSX) are allowed up to the burst limit
        for i in range(export_guard.burst):
            r = self.c.get("/api/security/audit-logs/export?fmt=csv", headers=self.h)
            self.assertEqual(r.status_code, 200, f"export #{i + 1} within the burst limit must pass: {r.text}")
        r_over = self.c.get("/api/security/audit-logs/export?fmt=csv", headers=self.h)
        self.assertEqual(r_over.status_code, 429, "exports beyond the burst limit must be rate limited")
        self.assertIn("retry-after", {k.lower(): v for k, v in r_over.headers.items()}, "RFC 6585: 429 should carry Retry-After")
        self.assertGreaterEqual(int(r_over.headers["retry-after"]), 1)
        # the limit is per user across all export endpoints (shared server resources)
        r_other = self.c.get("/api/security/audit-logs/export?fmt=xlsx", headers=self.h)
        self.assertEqual(r_other.status_code, 429, "the burst limit is shared across export endpoints")

    def test_export_guard_forgets_expired_users(self):
        # memory hygiene: a user whose burst window has fully expired must not keep an entry forever
        import time
        from collections import deque

        from app.core.guards import ExpensiveOpGuard
        g = ExpensiveOpGuard("test", burst=2, window_sec=60)
        g._starts[111] = deque([time.monotonic() - 120])  # long expired
        g._starts[222] = deque([time.monotonic() - 10])   # still inside the window
        g.acquire(333)
        self.assertNotIn(111, g._starts, "expired rate memory must be pruned")
        self.assertIn(222, g._starts, "live rate memory must be kept")
        self.assertIn(333, g._starts)
        g.release()

    def test_export_guard_409_while_one_is_running(self):
        self.assertTrue(export_guard._lock.acquire(blocking=False))  # simulate an export in flight
        try:
            for path in ["/api/admin/export/full", "/api/security/audit-logs/export?fmt=csv",
                         "/api/reports/profit-loss/export", "/api/reports/export?report_type=financial&fmt=pdf",
                         "/api/finance/daily-closing/export"]:
                r = self.c.get(path, headers=self.h)
                self.assertEqual(r.status_code, 409, f"{path}: expected 409 while an export runs, got {r.status_code}")
        finally:
            export_guard._lock.release()

    def test_openapi_documents_error_responses_on_owner_routers(self):
        spec = self.c.get("/openapi.json").json()
        for path, method in [("/api/users", "get"), ("/api/advances", "get"),
                             ("/api/security/audit-logs", "get"), ("/api/branches", "get"),
                             ("/api/attendance/report", "get"), ("/api/finance/expenses", "post")]:
            responses = spec["paths"][path][method]["responses"]
            self.assertIn("401", responses, f"{path}: 401 not documented")
            self.assertIn("403", responses, f"{path}: 403 not documented")
        # public endpoints must NOT claim auth errors
        for path, method in [("/api/health", "get"), ("/api/setup/state", "get")]:
            responses = spec["paths"][path][method]["responses"]
            self.assertNotIn("401", responses, f"{path} is public but documents 401")

    def test_openapi_health_documents_503(self):
        spec = self.c.get("/openapi.json").json()
        responses = spec["paths"]["/api/health"]["get"]["responses"]
        self.assertIn("200", responses)
        self.assertIn("503", responses, "the DB-failure path of /api/health is undocumented")


if __name__ == "__main__":
    unittest.main()
