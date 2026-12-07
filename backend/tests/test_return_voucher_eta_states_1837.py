"""The return voucher prints identity only for a return ETA actually has (#1837).

Measured on main: a cash sale of 114.00 with a full-line return had an outbox row for the sale (status `valid`) and no
row at all for the return, and the printed voucher carried a full `E-receipt UUID` and a QR pointing at
`preprod.invoicing.eta.gov.eg/receipts/search/...`. The paper told the customer the receipt was at the tax authority
while the return had never been sent.

Two rules, and this file holds both:

  * the return is scheduled in the outbox when it is created, like the sale (the same document has the same right to
    the queue);
  * the paper says what actually happened to the document: in the queue is "waiting to be sent", blocked is "not sent"
    with the reason, and only a submitted return prints the UUID and the QR. Absence of a row is "not known", never
    "sent" - the old code rebuilt the identity from the document and printed it as if it had been submitted.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_voucher_1837_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["PHARMACORE_ETA_CLIENT_ID"] = "id"
os.environ["PHARMACORE_ETA_CLIENT_SECRET"] = "secret"
os.environ["PHARMACORE_ETA_PRESHARED_KEY"] = "key"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'voucher1837.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import EtaOutbox, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import receipt_eta_detail, receipt_eta_notice  # noqa: E402
import support  # noqa: E402

# The suite freezes the business clock to midday on the 15th, and an e-receipt's dateTimeIssued is validated against
# real UTC - a frozen anchor in the future makes every document "issued in the future" and the outbox blocks it, which
# is a different test's subject. This module needs documents that actually queue, so it runs on the real clock.
REAL_CLOCK = True

ETA_SETTINGS = {
    "eta_enabled": "true", "eta_start_at": "2026-01-01T00:00:00", "tax_number": "774552901",
    "pharmacy_name_ar": "صيدلية الاختبار", "pharmacy_name_en": "Test Pharmacy",
    "eta_pos_serial": "POS-1", "eta_branch_code": "0", "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia", "eta_branch_street": "Main street", "eta_branch_building": "12",
}


class ReturnVoucherEtaStatesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.med_id = (db.query(Medicine).filter(Medicine.selling_price > 0, Medicine.controlled_class == "")
                          .order_by(Medicine.id).first().id)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = support.login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        put = cls.c.put("/api/settings", headers=cls.h, json={"settings": ETA_SETTINGS})
        assert put.status_code == 200, put.text
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1,
                                                                   "opening_cash": 500}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def a_return(self):
        """A fresh sale and a return of one unit from it, made through the API like the till makes them."""
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(200, sale.status_code, sale.text)
        item = sale.json()["items"][0]
        ret = self.c.post(f"/api/sales/{sale.json()['id']}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(200, ret.status_code, ret.text)
        return ret.json()["id"]

    def outbox_row(self, return_id):
        db = SessionLocal()
        try:
            return (db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == return_id)
                    .order_by(EtaOutbox.id.desc()).first())
        finally:
            db.close()

    def set_status(self, return_id, status, last_error=""):
        db = SessionLocal()
        try:
            row = (db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == return_id)
                   .order_by(EtaOutbox.id.desc()).first())
            self.assertIsNotNone(row, "the return has to be in the outbox for this state to mean anything")
            row.status, row.last_error = status, last_error
            db.commit()
        finally:
            db.close()

    def payload(self, return_id):
        r = self.c.get(f"/api/einvoice/returns/{return_id}/payload", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    # --- rule one: the return reaches the queue when it is made -------------------------

    def test_a_return_is_scheduled_in_the_outbox_when_it_is_created(self):
        return_id = self.a_return()
        row = self.outbox_row(return_id)
        self.assertIsNotNone(row, "a return is a document of its own at ETA and has the same right to the queue as the sale")
        self.assertEqual("queued", row.status, row.last_error)
        self.assertTrue((row.payload or "").strip(), "the queued document is stored, not just counted")

    # --- rule two: the paper says what actually happened --------------------------------

    def test_a_return_waiting_in_the_queue_prints_no_identity_and_says_it_is_waiting(self):
        return_id = self.a_return()
        body = self.payload(return_id)
        self.assertEqual("queued", body["state"])
        self.assertEqual("", body["eta_uuid"], "a return still in the queue has no UUID to print yet")
        self.assertEqual("", body["qr_tlv"], "and no QR: a QR names a document the tax authority does not have")
        en, ar = receipt_eta_notice({"state": body["state"]})  # the function returns (English, Arabic)
        self.assertIn("لسه ما اتبعتش للمصلحة", ar, ar)
        self.assertIn("هيتبعت", ar, ar)  # the way out: it will be sent, and the QR can be asked for then
        self.assertIn("not sent to the tax authority yet", en, en)

    def test_a_blocked_return_says_it_was_not_sent_and_prints_the_reason(self):
        return_id = self.a_return()
        self.set_status(return_id, "blocked", "eta_pos_serial missing on the branch")
        body = self.payload(return_id)
        self.assertEqual("blocked", body["state"])
        self.assertEqual("", body["eta_uuid"])
        self.assertEqual("", body["qr_tlv"])
        self.assertIn("eta_pos_serial missing", body["state_detail"])
        en, ar = receipt_eta_notice({"state": "blocked"})
        self.assertIn("ما اتبعتش", ar, ar)
        self.assertIn("NOT sent", en, en)
        self.assertEqual("Reason: eta_pos_serial missing on the branch",
                         receipt_eta_detail({"state": "blocked", "state_detail": body["state_detail"]}))

    def test_a_submitted_return_prints_its_identity(self):
        return_id = self.a_return()
        self.set_status(return_id, "valid")
        body = self.payload(return_id)
        self.assertNotIn(body["state"], ("queued", "blocked", "pending"), body)
        self.assertEqual(64, len(body["eta_uuid"]), body["eta_uuid"])
        self.assertTrue(body["qr_tlv"], "a submitted return carries the QR ETA was given")
        self.assertEqual(("", ""), receipt_eta_notice({"state": body["state"]}))

    def test_a_return_with_no_row_at_all_is_unknown_not_sent(self):
        return_id = self.a_return()
        db = SessionLocal()
        try:
            db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == return_id).delete()
            db.commit()
        finally:
            db.close()
        body = self.payload(return_id)
        self.assertEqual("pending", body["state"], "no row means the system does not know, and the paper must say so")
        self.assertEqual("", body["eta_uuid"])
        self.assertEqual("", body["qr_tlv"])
        _en, ar = receipt_eta_notice({"state": "pending"})
        self.assertIn("ما اتبعتش", ar, ar)


if __name__ == "__main__":
    unittest.main()
