"""A 403 on a role/permission guard leaves one low-noise ACCESS_DENIED audit row, rate limited."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_den_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'den.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def denied_rows():
    db = SessionLocal()
    try:
        return [(l.username, l.severity, l.details, l.branch_id) for l in db.query(AuditLog).filter(AuditLog.action == "ACCESS_DENIED").all()]
    finally:
        db.close()


class DeniedLogTests(unittest.TestCase):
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
        cls.admin = login(cls.c, "admin", "admin123")
        cls.cashier = login(cls.c, "cashier", "cash123")

    def setUp(self):
        sec.reset_denied_limiter()
        db = SessionLocal()
        db.query(AuditLog).filter(AuditLog.action == "ACCESS_DENIED").delete()
        db.commit()
        db.close()

    def test_owner_only_endpoint_refusal_is_logged(self):
        r = self.c.get("/api/security/audit-logs", headers=self.cashier)
        self.assertEqual(r.status_code, 403)
        rows = denied_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "cashier")
        self.assertEqual(rows[0][1], "info")
        self.assertIn("/api/security/audit-logs", rows[0][2])
        self.assertIsNotNone(rows[0][3])

    def test_repeats_are_rate_limited(self):
        for _ in range(25):
            self.assertEqual(self.c.get("/api/security/audit-logs", headers=self.cashier).status_code, 403)
        self.assertEqual(len(denied_rows()), 1)

    def test_hourly_cap(self):
        paths = [f"/api/security/audit-logs?x={i}" for i in range(5)]
        sec._DENIED_HOURLY_CAP = 3
        try:
            for i, p in enumerate(["/api/security/audit-logs", "/api/branches/1/overview", "/api/payroll/bonus", "/api/security/audit-logs/export", "/api/system-status"]):
                self.c.get(p, headers=self.cashier)
            self.assertLessEqual(len(denied_rows()), 3)
        finally:
            sec._DENIED_HOURLY_CAP = 60

    def test_allowed_and_no_row_for_admin(self):
        self.assertEqual(self.c.get("/api/security/audit-logs", headers=self.admin).status_code, 200)
        self.assertEqual(denied_rows(), [])

    def test_viewer_filters_denied_group(self):
        self.c.get("/api/security/audit-logs", headers=self.cashier)
        r = self.c.get("/api/security/audit-logs?group=denied", headers=self.admin)
        self.assertEqual(r.status_code, 200)
        self.assertEqual([l["action"] for l in r.json()], ["ACCESS_DENIED"])

    def test_refusal_still_403_when_logging_fails(self):
        orig = sec.SessionLocal
        sec.SessionLocal = None  # make the logger blow up internally
        try:
            self.assertEqual(self.c.get("/api/security/audit-logs", headers=self.cashier).status_code, 403)
        finally:
            sec.SessionLocal = orig


if __name__ == "__main__":
    unittest.main()
