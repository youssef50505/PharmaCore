"""The return voucher's UUID is stored when the return is made, not when the queue runs (#1772, return path, #1837).

QC measured it on the paper: the voucher printed 82beccc6…, the outbox held e60b07f8…, and 82beccc6… was not in the
database at all - a QR on the customer's voucher naming a document that does not exist, and a different UUID on every
reprint. The row is now stored at creation, and printing only ever reads what is stored.

The pending state is not silent: a return whose document could not be queued at creation is recorded in the log, so a
document the shop still owes ETA can be followed up instead of disappearing (#1837).
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_uuid_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'uuid.db').as_posix()}"
os.environ["PHARMACORE_ETA_CLIENT_ID"] = "id"
os.environ["PHARMACORE_ETA_CLIENT_SECRET"] = "secret"
os.environ["PHARMACORE_ETA_PRESHARED_KEY"] = "key"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import EtaOutbox, Medicine, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
import support  # noqa: E402

# The receipt's dateTimeIssued is the sale's own wall clock and is validated against the same clock, so this suite
# runs on the real business clock rather than the frozen one: a frozen anchor makes the document look like it was
# issued in the future and the sale's receipt is stored blocked, which hides what this test is about.
REAL_CLOCK = True

ETA_SETTINGS = {
    "eta_enabled": "true", "eta_start_at": "2026-01-01T00:00:00", "tax_number": "774552901",
    "pharmacy_name_ar": "صيدلية", "eta_pos_serial": "POS-1", "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia", "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main", "eta_branch_building": "1",
}


class ReturnReceiptUuidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for k, v in ETA_SETTINGS.items():
                row = db.query(SystemSetting).filter_by(key=k).first()
                if row is None:
                    db.add(SystemSetting(key=k, value=v))
                else:
                    row.value = v
            db.commit()
            cls.med_id = (db.query(Medicine).filter(Medicine.selling_price > 0, Medicine.controlled_class == "")
                          .order_by(Medicine.id).first().id)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = support.login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200
        sale = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": cls.med_id, "quantity": 2}]})
        assert sale.status_code == 200, sale.text
        cls.sale = sale.json()
        item = cls.sale["items"][0]
        ret = cls.c.post(f"/api/sales/{cls.sale['id']}/returns", headers=cls.h,
                         json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        assert ret.status_code == 200, ret.text
        cls.ret = ret.json()


    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def payload(self):
        r = self.c.get(f"/api/einvoice/returns/{self.ret['id']}/payload", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def stored(self):
        db = SessionLocal()
        try:
            row = (db.query(EtaOutbox)
                   .filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == self.ret["id"]).first())
            return None if row is None else row.uuid
        finally:
            db.close()

    def stored_row(self):
        db = SessionLocal()
        try:
            return (db.query(EtaOutbox)
                    .filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == self.ret["id"]).first())
        finally:
            db.close()

    def test_the_uuid_is_stored_when_the_return_is_made_not_when_the_queue_runs(self):
        stored = self.stored()
        self.assertTrue(stored, "the return has its own receipt row the moment it is made, before any queue run")
        # the row exists and holds the uuid before anything ran - that is what this test is about. The paper still
        # says nothing: a queued document has no identity on the customer's voucher (#1837), which the sibling test
        # below covers from the other side once it has been submitted.
        self.assertEqual("", self.payload()["eta_uuid"], "a queued voucher prints no identity")
        # nothing has run: this is the row the return created, not one a queue run made afterwards
        self.assertEqual("queued", self.stored_row().status, "no submission has happened in this test")

    def test_after_submission_the_same_return_prints_the_stored_code_and_qr(self):
        # the paper the customer keeps must show the document that was actually submitted, code and QR together
        db = SessionLocal()
        try:
            row = (db.query(EtaOutbox)
                   .filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == self.ret["id"]).first())
            stored = row.uuid
            row.status = "submitted"
            db.commit()
        finally:
            db.close()
        body = self.payload()
        self.assertEqual(stored, body["eta_uuid"])
        self.assertTrue(body["qr_tlv"], "a submitted return's voucher carries the QR of that document")
        self.assertIn(body["state"], ("ok", "submitted"))
        db = SessionLocal()
        try:  # back to the state the return was created in, so the tests after this one see an unsubmitted row
            db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return",
                                       EtaOutbox.return_id == self.ret["id"]).update({"status": "queued"})
            db.commit()
        finally:
            db.close()

    def test_z_a_return_with_no_stored_receipt_prints_no_uuid_and_no_qr(self):
        # no row means no document at ETA: the voucher prints the notice, never a code nobody stored
        db = SessionLocal()
        try:
            db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return",
                                       EtaOutbox.return_id == self.ret["id"]).delete()
            db.commit()
        finally:
            db.close()
        body = self.payload()
        self.assertEqual("pending", body["state"])
        self.assertFalse(body["eta_uuid"], "a return with no stored document prints no UUID")
        self.assertFalse(body["qr_tlv"], "and no QR: an empty or invented code is worse than none")
        # the voucher prints its notice from this state (ReturnVoucherModal), so the state is the guard here

    def test_a_return_that_cannot_be_queued_is_recorded_as_pending(self):
        # ETA switched off is the honest case: the return still stands, the paper says "not submitted", and the log
        # keeps the document the shop still owes instead of letting it vanish
        db = SessionLocal()
        try:
            db.query(SystemSetting).filter(SystemSetting.key == "eta_enabled").update({"value": "false"})
            db.commit()
        finally:
            db.close()
        try:
            with self.assertLogs("app.modules.pos.returns_service", level="INFO") as logs:
                sale = self.c.post("/api/sales", headers=self.h, json={
                    "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                    "items": [{"medicine_id": self.med_id, "quantity": 1}]})
                self.assertEqual(200, sale.status_code, sale.text)
                body = sale.json()
                ret = self.c.post(f"/api/sales/{body['id']}/returns", headers=self.h,
                                  json={"items": [{"sale_item_id": body["items"][0]["id"], "quantity": 1}]})
                self.assertEqual(200, ret.status_code, ret.text)
            self.assertTrue(any("pending" in line for line in logs.output), logs.output)
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "eta_enabled").update({"value": "true"})
                db.commit()
            finally:
                db.close()

    def test_reprinting_the_same_return_names_the_same_document(self):
        # reprinted after ETA took it: a queued voucher prints no identity at all (#1837), so the document it names
        # can only be compared once there is one to name
        db = SessionLocal()
        try:
            db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return",
                                       EtaOutbox.return_id == self.ret["id"]).update({"status": "submitted"})
            db.commit()
        finally:
            db.close()
        try:
            first = self.payload()["eta_uuid"]
            second = self.payload()["eta_uuid"]
            self.assertEqual(first, second)
            self.assertEqual(self.stored(), second)
        finally:
            db = SessionLocal()
            try:  # leave the row as the return created it, for the tests after this one
                db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return",
                                           EtaOutbox.return_id == self.ret["id"]).update({"status": "queued"})
                db.commit()
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
