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
from app.core.audit_integrity import GENESIS, compute_entry_hash, verify_audit_chain  # noqa: E402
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

    def test_tail_truncation_with_tip_rewind_is_detected(self):
        db = SessionLocal()
        try:
            for i in range(5):
                self._write(db, f"TEST_{i}")
            rows = db.query(AuditLog).order_by(AuditLog.id).all()
            # An attacker with SQL access (a stolen backup) but no secret deletes the last two
            # rows and rewinds the chain tip to the new tail's own stored hash.
            db.execute(sa.delete(AuditLog).where(AuditLog.id.in_([r.id for r in rows[3:]])))
            db.execute(sa.update(AuditChainState).where(AuditChainState.id == 1).values(tip=rows[2].entry_hash))
            db.commit()
            result = verify_audit_chain(db)
            self.assertFalse(result["ok"], result)
        finally:
            db.close()

    def test_migration_0062_backfills_existing_state(self):
        """A pre-0062 database (tip-only chain state) gets sealed_count + mac backfilled so its
        existing sealed log still verifies, and a tail truncation after the upgrade is detected."""
        import datetime as dt
        import types
        from alembic import command
        from alembic.config import Config
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import sessionmaker

        own_path = TMP / "pre0062.db"
        if own_path.exists():
            own_path.unlink()
        own = create_engine(f"sqlite:///{own_path.as_posix()}")
        cfg = Config(str(Path(__file__).resolve().parent.parent / "alembic.ini"))
        cfg.set_main_option("script_location", str(Path(__file__).resolve().parent.parent / "migrations"))
        try:
            with own.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "0061_claim_settlement_drawer")
            db = sessionmaker(bind=own)()
            try:
                # Three rows sealed by the pre-0062 code: chained hashes, tip-only state row.
                prev = GENESIS
                for i in range(3):
                    fake = types.SimpleNamespace(
                        user_id=None, session_id=None, branch_id=None, username="old",
                        action=f"OLD_{i}", entity_type="", entity_id="", details="",
                        ip_address="127.0.0.1", severity="info",
                        created_at=dt.datetime(2026, 12, 1, 10, i),
                    )
                    h = compute_entry_hash(prev, fake)
                    db.execute(text(
                        "INSERT INTO audit_logs (username, action, entity_type, entity_id, details,"
                        " ip_address, severity, created_at, entry_hash)"
                        " VALUES (:u, :a, '', '', '', '127.0.0.1', 'info', :c, :h)"
                    ), {"u": "old", "a": f"OLD_{i}", "c": "2026-12-01 10:0%d:00" % i, "h": h})
                    prev = h
                db.execute(text("INSERT INTO audit_chain_state (id, tip) VALUES (1, :t)"), {"t": prev})
                db.commit()
                with own.begin() as conn:
                    cfg.attributes["connection"] = conn
                    command.upgrade(cfg, "head")
                result = verify_audit_chain(db)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["checked_rows"], 3)
                # A tail truncation after the upgrade is caught.
                last_id = db.execute(text("SELECT MAX(id) FROM audit_logs")).scalar_one()
                rows = db.execute(text("SELECT entry_hash FROM audit_logs ORDER BY id")).fetchall()
                db.execute(text("DELETE FROM audit_logs WHERE id = :i"), {"i": last_id})
                db.execute(text("UPDATE audit_chain_state SET tip = :t WHERE id = 1"), {"t": rows[-2][0]})
                db.commit()
                result = verify_audit_chain(db)
                self.assertFalse(result["ok"], result)
                self.assertEqual(result["reason"], "chain_state_mismatch")
            finally:
                db.close()
        finally:
            own.dispose()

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
