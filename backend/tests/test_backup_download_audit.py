"""Downloading a backup hands out the whole database (decrypted), so it must leave an audit entry,
like the diagnostics bundle does (D58)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bakdl_audit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bakdl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class BackupDownloadAuditTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_download_is_audited(self):
        r = self.c.post("/api/security/backup", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        name = r.json()["filename"]
        self.addCleanup(lambda: (_dbm.BACKUP_DIR / name).exists() and (_dbm.BACKUP_DIR / name).unlink())
        self.assertEqual(self.c.get(f"/api/security/backup/download/{name}", headers=self.h["admin"]).status_code, 200)
        db = SessionLocal()
        try:
            rows = db.query(AuditLog).filter(AuditLog.action == "BACKUP_DOWNLOADED", AuditLog.entity_id == name).all()
        finally:
            db.close()
        self.assertEqual(len(rows), 1)

    def test_missing_file_is_not_audited(self):
        self.assertEqual(self.c.get("/api/security/backup/download/nope_missing.db", headers=self.h["admin"]).status_code, 404)
        db = SessionLocal()
        try:
            n = db.query(AuditLog).filter(AuditLog.action == "BACKUP_DOWNLOADED", AuditLog.entity_id == "nope_missing.db").count()
        finally:
            db.close()
        self.assertEqual(n, 0)


if __name__ == "__main__":
    unittest.main()
