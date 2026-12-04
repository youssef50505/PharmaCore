"""A pay-at-the-door delivery receipt has to say what the driver must collect.

The invoice is printed with "Paid / Change 0.00 / 0.00" and no other money line, so the paper the driver carries says
nothing about the cash he is supposed to bring back, and a short collection (which becomes the customer's debt) is
invisible on it too."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receipt_door_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Driver, Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import _sale_receipt_rows  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReceiptDoorCollectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            drv = db.query(Driver).first() or Driver(name="Receipt Driver", phone="01000000077", is_active=True)
            db.add(drv)
            db.commit()
            cls.driver_id = drv.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text
        cu = cls.c.post("/api/customers", headers=cls.admin,
                        json={"name_en": "Door Buyer", "phone": "01200120077", "address": "12 Nile Street"}).json()
        cls.customer_id = cu["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def door_order(self, quantity=2):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "order_type": "delivery",
            "collect_at_door": True, "driver_id": self.driver_id, "customer_id": self.customer_id,
            "customer_address": "12 Nile Street", "items": [{"medicine_id": self.med_id, "quantity": quantity}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def rows_for(self, sale_id):
        db = SessionLocal()
        try:
            return _sale_receipt_rows(db.get(Sale, sale_id))
        finally:
            db.close()

    def labels(self, rows):
        return {r[3]: r[4] for r in rows}

    def test_a_an_order_the_driver_will_collect_says_how_much(self):
        sale = self.door_order()
        rows = self.rows_for(sale["id"])
        total = Decimal(str(sale["total_amount"]))
        self.assertIn("To collect at the door", self.labels(rows), f"the receipt says nothing about the cash to collect: {rows}")
        self.assertEqual(Decimal(self.labels(rows)["To collect at the door"]), total, rows)

    def test_b_a_short_collection_shows_what_was_collected_and_what_is_owed(self):
        sale = self.door_order()
        total = Decimal(str(sale["total_amount"]))
        short = Decimal("100.00")
        db = SessionLocal()
        try:  # the driver delivered and handed over less than the bill
            s = db.get(Sale, sale["id"])
            s.delivery_status, s.delivery_collected = "delivered", float(short)
            db.commit()
        finally:
            db.close()
        labels = self.labels(self.rows_for(sale["id"]))
        self.assertEqual(Decimal(labels.get("Collected at the door", "0")), short, labels)
        self.assertEqual(Decimal(labels.get("On account", "0")), total - short, labels)
        self.assertNotIn("To collect at the door", labels, "an order already delivered still asks for the cash")

    def test_c_a_pickup_sale_gets_no_door_line(self):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": float(self.price * 2),
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        labels = self.labels(self.rows_for(r.json()["id"]))
        self.assertNotIn("To collect at the door", labels, labels)
        self.assertNotIn("Collected at the door", labels, labels)
