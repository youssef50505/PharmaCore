"""The slip the till prints carries the seller identity the law requires, whoever rings the sale (#1773).

The QR, the UUID and the state notice belong to the ETA notice block (#1780). What the endpoint owes that block is the
seller: who sold it, where, under which registration and from which till - and nothing at all when the shop cannot
send, so a paper that is not an e-receipt never looks like one.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_slip_identity_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'slip.db').as_posix()}"
# a paper only carries an e-receipt identity when the shop can actually send one (#1780): the same credentials the
# queue's own tests hold
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "id")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import EtaOutbox, Medicine, Sale, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123")}
SETTINGS = {
    "eta_enabled": "true",
    "tax_number": "774552901",
    "pharmacy_name_ar": "صيدلية النور",
    "pharmacy_name_en": "Al Nour Pharmacy",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "El Geish",
    "eta_branch_building": "12",
}


class SlipIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            for key, value in SETTINGS.items():
                row = db.query(SystemSetting).filter_by(key=key).first()
                if row is None:
                    db.add(SystemSetting(key=key, value=value))
                else:
                    row.value = value
            med = (db.query(Medicine)
                   .filter(Medicine.requires_prescription == False,  # noqa: E712
                           Medicine.controlled_class == "",
                           Medicine.is_active == True)  # noqa: E712
                   .first())
            med.egs_tax_code = "EG-100001-0001"
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (user, password) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": password})
            assert r.status_code == 200, (role, r.text)
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"],
                          json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [{"medicine_id": self.med_id, "quantity": 1}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def payload(self, sale_id, role="assistant"):
        return self.c.get(f"/api/einvoice/sales/{sale_id}/payload", headers=self.h[role])

    def queue_it(self, sale_id: int, uuid: str, status: str = "queued") -> None:
        """Put the sale in the outbox exactly as the worker does: the JSON that is hashed and sent holds the UUID."""
        db = SessionLocal()
        try:
            sale = db.get(Sale, sale_id)
            doc = {"header": {"uuid": uuid, "dateTimeIssued": "2026-12-07T04:10:00Z"},
                   "totalAmount": sale.total_amount}
            db.add(EtaOutbox(branch_id=1, doc_kind="sale", sale_id=sale_id, pos_serial="POS-1",
                             receipt_number=sale.invoice_number, uuid=uuid, payload=json.dumps(doc),
                             status=status, total_amount=sale.total_amount))
            sale.eta_uuid = uuid
            db.commit()
        finally:
            db.close()

    def test_the_slip_carries_the_seller_identity(self):
        """The paper names the shop, its address, its registration, the branch and the till that rang the sale."""
        sale = self.sell()
        self.queue_it(sale["id"], "B" * 64)
        body = self.payload(sale["id"]).json()
        identity = body["identity"]
        self.assertIsNotNone(identity, body)
        self.assertEqual(identity["rin"], "774552901")
        self.assertEqual(identity["branch_code"], "0")
        self.assertEqual(identity["pos_serial"], "POS-1")
        self.assertEqual(identity["seller_name"], "صيدلية النور")
        # the same address the document sent to ETA carries, in the same order (#1781)
        self.assertEqual(identity["address"], "El Geish, 12, Ismailia, Ismailia")

    def test_the_identity_carries_no_uuid_and_no_qr(self):
        """The UUID and the QR are the ETA notice block's, so the seller block must not print a second copy (#1780)."""
        sale = self.sell()
        self.queue_it(sale["id"], "C" * 64)
        identity = self.payload(sale["id"]).json()["identity"]
        self.assertNotIn("uuid", identity)
        self.assertNotIn("qr", identity)
        self.assertNotIn("C" * 64, json.dumps(identity))

    def test_a_shop_that_cannot_send_prints_no_identity(self):
        """With sending switched off the paper is not an e-receipt: it prints no seller block at all."""
        db = SessionLocal()
        try:
            db.query(SystemSetting).filter_by(key="eta_enabled").update({"value": "false"})
            db.commit()
        finally:
            db.close()
        try:
            sale = self.sell()
            body = self.payload(sale["id"]).json()
            self.assertEqual(body["state"], "disabled")
            self.assertIsNone(body["identity"])
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter_by(key="eta_enabled").update({"value": "true"})
                db.commit()
            finally:
                db.close()

    def test_an_unsubmitted_sale_has_no_identity_and_no_uuid(self):
        sale = self.sell()
        body = self.payload(sale["id"]).json()
        self.assertEqual(body["state"], "pending")
        self.assertIsNone(body["identity"])
        self.assertEqual(body["eta_uuid"], "")


if __name__ == "__main__":
    unittest.main()
