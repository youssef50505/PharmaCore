"""A restore rolls the database back; ETA does not roll back with it.

Snapshot at 22:00, receipts sent at 22:05, restore at 23:30: without carrying the accepted receipts forward the
restored outbox says `queued` and the worker submits a second copy of a receipt the tax authority already has.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reta_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reta.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, EtaOutbox, EtaPosChain, Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class RestoreKeepsEtaStateTests(unittest.TestCase):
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

    def test_a_receipt_eta_accepted_is_not_sent_again_after_a_restore(self):
        admin = login(self.c, "admin", "admin123")
        uuid = "a" * 64
        db = SessionLocal()
        try:
            db.add(Sale(id=9001, invoice_number="INV-9001", branch_id=1, cashier_id=1, subtotal=100.0,
                        discount_amount=0.0, tax_amount=0.0, total_amount=100.0, amount_paid=100.0,
                        payment_method="cash", status="completed", created_at=datetime(2026, 2, 1, 10, 0, 0),
                        eta_status="queued", eta_uuid=uuid))
            db.flush()  # the outbox row points at the sale
            db.add(EtaOutbox(branch_id=1, doc_kind="sale", sale_id=9001, pos_serial="POS-1", receipt_number="INV-9001",
                             uuid=uuid, status="queued", attempts=1, created_at=datetime(2026, 2, 1, 10, 0, 0),
                             updated_at=datetime(2026, 2, 1, 10, 0, 0)))
            db.add(EtaPosChain(pos_serial="POS-1", last_uuid="old-chain"))
            db.commit()
        finally:
            db.close()

        # the snapshot the owner will restore: the receipt is still unsent in it
        name = self.c.post("/api/security/backup", headers=admin).json()["filename"]

        # 22:05 - ETA accepts the receipt, after the snapshot was taken
        db = SessionLocal()
        try:
            row = db.query(EtaOutbox).filter(EtaOutbox.uuid == uuid).one()
            row.status, row.submission_uuid, row.long_id = "submitted", "SUBMISSION-1", "LONG-1"
            row.attempts, row.next_attempt_at = 1, None
            sale = db.get(Sale, 9001)
            sale.eta_status = "submitted"
            db.query(EtaPosChain).filter(EtaPosChain.pos_serial == "POS-1").one().last_uuid = uuid
            db.commit()
        finally:
            db.close()

        r = self.c.post(f"/api/security/restore/{name}", headers=admin, json={"confirm": name})
        self.assertEqual(r.status_code, 200, r.text)

        db = SessionLocal()
        try:
            row = db.query(EtaOutbox).filter(EtaOutbox.uuid == uuid).one()
            self.assertEqual(row.status, "submitted")  # not back to queued: ETA already has this receipt
            self.assertEqual(row.submission_uuid, "SUBMISSION-1")
            self.assertEqual(row.long_id, "LONG-1")
            self.assertIsNone(row.next_attempt_at)
            self.assertEqual(db.get(Sale, 9001).eta_status, "submitted")
            # the chain the next receipt links to is what ETA has, not what the snapshot had
            self.assertEqual(db.query(EtaPosChain).filter(EtaPosChain.pos_serial == "POS-1").one().last_uuid, uuid)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
