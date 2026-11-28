"""Audit log hash chain: sealed rows verify, tampering (edit, delete) is detected,
pre-migration rows without a hash are reported as legacy, and the verify endpoint is owner-only."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_auditint_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'audit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sqlalchemy as sa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditChainState, AuditLog  # noqa: E402
from app.core.security import log_audit  # noqa: E402
from app.core.audit_integrity import GENESIS, verify_audit_chain  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AuditIntegrityTests(unittest.TestCase):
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

    def setUp(self):
        db = SessionLocal()
        try:
            db.execute(sa.delete(AuditLog))
            db.execute(sa.delete(AuditChainState))
            db.commit()
        finally:
            db.close()

    def _write(self, db, action, details=""):
        log_audit(db, action, "test", "1", details, username="tester")
        db.commit()

    def test_rows_are_sealed_and_verify_ok(self):
        db = SessionLocal()
        try:
            for i in range(3):
                self._write(db, f"TEST_{i}", f"row {i}")
            rows = db.query(AuditLog).order_by(AuditLog.id).all()
            self.assertEqual(len(rows), 3)
            self.assertTrue(all(r.entry_hash and len(r.entry_hash) == 64 for r in rows))
            self.assertEqual(len({r.entry_hash for r in rows}), 3)  # no two rows share a hash
            tip = db.execute(sa.select(AuditChainState.tip).where(AuditChainState.id == 1)).scalar_one()
            self.assertEqual(tip, rows[-1].entry_hash)
            result = verify_audit_chain(db)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["checked_rows"], 3)
            self.assertEqual(result["legacy_rows"], 0)
        finally:
            db.close()

    def test_edit_is_detected(self):
        db = SessionLocal()
        try:
            for i in range(3):
                self._write(db, f"TEST_{i}")
            mid = db.query(AuditLog).order_by(AuditLog.id).all()[1]
            db.execute(sa.update(AuditLog).where(AuditLog.id == mid.id).values(details="rewritten by attacker"))
            db.commit()
            result = verify_audit_chain(db)
            self.assertFalse(result["ok"])
            self.assertEqual(result["first_bad_id"], mid.id)
            self.assertEqual(result["reason"], "hash_mismatch")
        finally:
            db.close()

    def test_delete_is_detected(self):
        db = SessionLocal()
        try:
            for i in range(3):
                self._write(db, f"TEST_{i}")
            mid = db.query(AuditLog).order_by(AuditLog.id).all()[1]
            db.execute(sa.delete(AuditLog).where(AuditLog.id == mid.id))
            db.commit()
            result = verify_audit_chain(db)
            self.assertFalse(result["ok"])
        finally:
            db.close()

    def test_legacy_rows_are_reported_not_failed(self):
        db = SessionLocal()
        try:
            # A pre-migration row: straight SQL insert, no seal.
            db.execute(sa.text(
                "INSERT INTO audit_logs (username, action, entity_type, entity_id, details, ip_address, severity, created_at)"
                " VALUES ('old', 'OLD_ACTION', '', '', '', '127.0.0.1', 'info', '2026-01-01 00:00:00')"
            ))
            db.commit()
            self._write(db, "TEST_NEW")
            result = verify_audit_chain(db)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["legacy_rows"], 1)
            self.assertEqual(result["checked_rows"], 1)
        finally:
            db.close()

    def test_empty_log_verifies(self):
        db = SessionLocal()
        try:
            self.assertTrue(verify_audit_chain(db)["ok"])
        finally:
            db.close()

    def test_verify_endpoint_owner_only(self):
        r = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text)
        owner = {"Authorization": f"Bearer {r.json()['access_token']}"}
        ok = self.c.get("/api/security/audit-logs/verify", headers=owner)
        self.assertEqual(ok.status_code, 200, ok.text)
        body = ok.json()
        self.assertIn("ok", body)
        self.assertIn("checked_rows", body)
        self.assertTrue(body["ok"], body)  # logins above wrote sealed rows
        self.assertEqual(self.c.get("/api/security/audit-logs/verify").status_code, 401)


if __name__ == "__main__":
    unittest.main()
