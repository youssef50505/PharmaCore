"""Diagnostics bundle: owner-only, complete, free of secrets, audited, and it changes nothing else."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_diag_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'diag.db').as_posix()}"
SECRET = "s3cr3t-value-that-must-never-leak-0123456789"
os.environ["PHARMACORE_SECRET_KEY"] = SECRET
# PHARMACORE_BACKUP_KEY is set per test in setUp (patch.dict): an import-time value leaked into every other module
# collected in the same pytest process and made unrelated backup tests write .enc files.
os.environ["PHARMACORE_ADMIN_PASSWORD"] = "owner-password-must-not-leak"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.platform.system_status import record_server_error  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DiagnosticsTests(unittest.TestCase):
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

    def setUp(self):
        # other test modules in the same process rewrite the environment at import: set what these tests read now
        import unittest.mock as m
        p = m.patch.dict(os.environ, {"PHARMACORE_SECRET_KEY": SECRET, "PHARMACORE_BACKUP_KEY": "backup-passphrase-must-not-leak",
                                      "PHARMACORE_ADMIN_PASSWORD": "owner-password-must-not-leak",
                                      "DATABASE_URL": f"sqlite:///{(TMP / 'diag.db').as_posix()}"})
        p.start()
        self.addCleanup(p.stop)

    def test_1_owner_gets_one_json_file_with_all_sections(self):
        record_server_error("GET", "/api/x", "rid-test-1", ValueError("secret detail not stored"))
        r = self.c.get("/api/admin/diagnostics", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("attachment; filename=", r.headers["content-disposition"])
        self.assertIn("pharmacore-diagnostics-", r.headers["content-disposition"])
        self.assertEqual(r.headers["cache-control"], "no-store")
        b = json.loads(r.text)
        for key in ("versions", "config", "database", "migrations", "last_backup", "errors_24h", "recent_server_errors", "counts", "integrity"):
            self.assertIn(key, b)
        self.assertEqual(b["versions"]["app"], app.version)
        self.assertIn("fastapi", b["versions"]["packages"])
        self.assertEqual(b["database"]["dialect"], engine.dialect.name)
        self.assertEqual(b["recent_server_errors"][0]["request_id"], "rid-test-1")
        self.assertGreater(b["integrity"]["checks_run"], 25)
        self.assertGreaterEqual(b["counts"]["users"], 1)

    def test_2_no_secrets_anywhere(self):
        r = self.c.get("/api/admin/diagnostics", headers=self.admin)
        for leaked in (SECRET, "backup-passphrase-must-not-leak", "owner-password-must-not-leak", "diag.db", "admin123"):
            self.assertNotIn(leaked, r.text)
        cfg = json.loads(r.text)["config"]
        self.assertEqual(cfg["secrets"]["PHARMACORE_SECRET_KEY"], "set")
        self.assertEqual(cfg["secrets"]["PHARMACORE_BACKUP_KEY"], "set")
        self.assertEqual(cfg["secrets"]["DATABASE_URL"], "set")
        self.assertTrue(all(v in ("set", "not set") for v in cfg["secrets"].values()))
        self.assertIsInstance(cfg["cors_origins"], list)

    def test_3_owner_only_and_audited(self):
        self.assertEqual(self.c.get("/api/admin/diagnostics").status_code, 401)
        h = login(self.c, "pharmacist", "pharma123")
        self.assertEqual(self.c.get("/api/admin/diagnostics", headers=h).status_code, 403)
        db = SessionLocal()
        try:
            n = db.query(AuditLog).filter(AuditLog.action == "DIAGNOSTICS_DOWNLOADED").count()
        finally:
            db.close()
        self.assertGreaterEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
