"""Downloading the audit log leaves an audit row (who, format, how many rows)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_auditexp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'a.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


class AuditExportRowTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_export_is_audited(self):
        from app.core.guards import export_guard
        export_guard.reset()
        sec.clear_failed_logins("login:admin")
        r = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        for fmt in ("csv", "xlsx"):
            resp = self.c.get(f"/api/security/audit-logs/export?fmt={fmt}", headers=h)
            self.assertEqual(resp.status_code, 200, resp.text[:200])
        db = SessionLocal()
        try:
            rows = db.query(AuditLog).filter(AuditLog.action == "AUDIT_LOG_EXPORTED").order_by(AuditLog.id).all()
        finally:
            db.close()
        self.assertEqual(len(rows), 2)
        self.assertIn("csv", rows[0].details)
        self.assertIn("xlsx", rows[1].details)
        self.assertEqual(rows[0].username, "admin")


if __name__ == "__main__":
    unittest.main()
