"""System Health data for the owner: database size, last backup age, error counts, migration state, JSON logs."""
import json
import logging
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sysstat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sysstat.db').as_posix()}"
TEST_BACKUP_DIR = TMP / "backups"  # last_backup reads this module's own folder, not whatever another module left
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.logging_setup import JsonFormatter  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.platform.system_status import migration_state, record_server_error  # noqa: E402
from app.core import clock


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class SystemStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)

        @app.get("/api/_test_boom")
        def boom():
            raise RuntimeError("boom")

    @classmethod
    def tearDownClass(cls):
        app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) != "/api/_test_boom"]
        app.openapi_schema = None  # the matrix test walks every route of the shared app
        engine.dispose()

    def status(self):
        r = self.c.get("/api/admin/system-status", headers=login(self.c, "admin", "admin123"))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_owner_only(self):
        for user, pw in (("cashier", "cash123"), ("pharmacist", "pharma123"), ("shift", "shift123")):
            r = self.c.get("/api/admin/system-status", headers=login(self.c, user, pw))
            self.assertEqual(r.status_code, 403, user)
        self.assertEqual(self.c.get("/api/admin/system-status").status_code, 401)

    def test_shape_and_database_size(self):
        d = self.status()
        for key in ("database", "last_backup", "errors", "migrations", "log_format", "generated_at"):
            self.assertIn(key, d)
        self.assertEqual(d["database"]["engine"], engine.dialect.name)
        self.assertGreater(d["database"]["size_mb"], 0)

    def test_last_backup_age(self):
        h = login(self.c, "admin", "admin123")
        r = self.c.post("/api/security/backup", json={}, headers=h)
        self.assertIn(r.status_code, (200, 201), r.text)
        # the suite freezes the business clock (conftest); age the file by that same clock
        import app.core.database as db_mod
        from app.core import clock as _clock
        import os as _os
        f = Path(db_mod.BACKUP_DIR) / r.json()["filename"]
        t = _clock.now().replace(tzinfo=_clock.APP_TZ).timestamp()  # epoch of the Cairo wall time, TZ-independent
        _os.utime(f, (t, t))
        d = self.status()
        self.assertEqual(d["last_backup"]["filename"], r.json()["filename"])
        self.assertLess(d["last_backup"]["age_hours"], 0.1)
        self.assertGreaterEqual(d["last_backup"]["count"], 1)

    def test_server_errors_counted_for_24_hours_only(self):
        before = self.status()["errors"]["server_errors_24h"]
        r = self.c.get("/api/_test_boom")
        self.assertEqual(r.status_code, 500)
        self.assertEqual(self.status()["errors"]["server_errors_24h"], before + 1)
        db = SessionLocal()
        try:
            db.add(AuditLog(username="system", action="SERVER_ERROR", severity="error",
                            details="old", created_at=clock.now() - timedelta(hours=30)))
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.status()["errors"]["server_errors_24h"], before + 1)

    def test_error_rows_are_capped_per_hour(self):
        from app.modules.platform import system_status as ss
        db = SessionLocal()
        try:
            n0 = db.query(AuditLog).filter(AuditLog.action == "SERVER_ERROR").count()
        finally:
            db.close()
        for _ in range(ss.MAX_ERROR_ROWS_PER_HOUR + 20):
            record_server_error("GET", "/x", "rid", RuntimeError("x"))
        db = SessionLocal()
        try:
            n1 = db.query(AuditLog).filter(AuditLog.action == "SERVER_ERROR").count()
            db.query(AuditLog).filter(AuditLog.action == "SERVER_ERROR", AuditLog.entity_id == "rid").delete()
            db.commit()
        finally:
            db.close()
        self.assertLessEqual(n1 - n0, ss.MAX_ERROR_ROWS_PER_HOUR)

    def test_migration_states(self):
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        self.assertEqual(migration_state()["state"], "not_tracked")
        head = migration_state()["head"]
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            conn.execute(text("INSERT INTO alembic_version VALUES ('0001_baseline')"))
        st = migration_state()
        self.assertEqual(st["state"], "pending")
        # every revision after the baseline is pending, newest first; no hardcoded revision ids
        self.assertTrue(st["pending"])
        self.assertEqual(st["pending"][0], head)
        self.assertNotIn("0001_baseline", st["pending"])
        with engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :h"), {"h": head})
        self.assertEqual(migration_state()["state"], "up_to_date")
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE alembic_version"))

    def test_json_log_line(self):
        rec = logging.LogRecord("pharmacore", logging.WARNING, __file__, 1, "disk %s", ("low",), None)
        out = json.loads(JsonFormatter().format(rec))
        self.assertEqual(out["level"], "WARNING")
        self.assertEqual(out["message"], "disk low")
        self.assertEqual(out["logger"], "pharmacore")
        self.assertIn("ts", out)
        try:
            raise ValueError("bad")
        except ValueError:
            import sys as _s
            rec = logging.LogRecord("pharmacore", logging.ERROR, __file__, 1, "failed", (), _s.exc_info())
        self.assertIn("ValueError", json.loads(JsonFormatter().format(rec))["exception"])


if __name__ == "__main__":
    unittest.main()
