"""EPTTS packs follow refunds and returns: the pack is free to sell again and a return event is queued."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eptts_flow_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eptts_flow.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import EpttsEvent, Medicine, SaleItemSerial, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SCAN = "(01)06212345678903(21)SERFLOW1(17)401231(10)B1"


class EpttsRefundFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, qty=1):
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": qty}],
                                                            "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def record(self, sale, scan):
        return self.c.post(f"/api/eptts/sales/{sale['id']}/packs", headers=self.h, json={"packs": [{"scan": scan, "sale_item_id": sale["items"][0]["id"]}]})

    def reason(self, scan):
        return self.c.post("/api/eptts/check", headers=self.h, json={"scan": scan}).json()["reason"]

    def return_events(self, sale_id):
        db = SessionLocal()
        try:
            return db.query(EpttsEvent).filter(EpttsEvent.sale_id == sale_id, EpttsEvent.event_type == "return").count()
        finally:
            db.close()

    def test_full_refund_frees_the_pack_and_queues_a_return_event(self):
        scan = "(01)06212345678903(21)SERFULL(17)401231(10)B1"
        sale = self.sale()
        self.assertEqual(self.record(sale, scan).status_code, 200)
        self.assertEqual(self.reason(scan), "already_dispensed")
        self.assertEqual(self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h).status_code, 200)
        self.assertNotEqual(self.reason(scan), "already_dispensed")
        self.assertEqual(self.return_events(sale["id"]), 1)

    def test_partial_return_keeps_the_pack_until_the_line_is_fully_back(self):
        scan = "(01)06212345678903(21)SERPART(17)401231(10)B1"
        sale = self.sale(qty=2)
        item_id = sale["items"][0]["id"]
        self.assertEqual(self.record(sale, scan).status_code, 200)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": item_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.reason(scan), "already_dispensed")
        self.assertEqual(self.return_events(sale["id"]), 0)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": item_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotEqual(self.reason(scan), "already_dispensed")
        self.assertEqual(self.return_events(sale["id"]), 1)

    def test_packs_cannot_be_recorded_on_a_refunded_sale(self):
        sale = self.sale()
        self.assertEqual(self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h).status_code, 200)
        r = self.record(sale, "(01)06212345678903(21)SERLATE(17)401231(10)B1")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "sale_not_completed"), r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(SaleItemSerial).filter(SaleItemSerial.serial == "SERLATE").count(), 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
