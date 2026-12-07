"""Cash with the drivers (1050) in the ledger, hand-computed.

A 40.00 door sale: the driver brings back 30.00 and hands 20.00 of it into the drawer. So 10.00 is still with him
(1050), the 10.00 he did not collect is the customer's debt (1100) and the 20.00 is cash (1000). Handing over the
other 10.00 empties 1050. Refunded in full the customer gets his 30.00 back and the books return to where they were."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custody_ledger_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 't.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, MedicineBatch, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DriverCustodyLedger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            m = Medicine(name_en="Custody", name_ar="عهدة", barcode="CUS1", purchase_price=10, selling_price=40,
                         min_stock=0, strips_per_box=1, tablets_per_strip=1,
                         tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="C-1", quantity=100, purchase_price=10,
                                 expiry_date=clock.today() + timedelta(days=400)))
            drv = User(username="cusdrv", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            driver = Driver(name="cusdrv", phone="01000000088", user_id=drv.id, is_active=True)
            cu = Customer(name_en="Custody Payer", name_ar="دافع", phone="01000000044", address="12 Nile St")
            db.add_all([driver, cu])
            db.commit()
            cls.med, cls.driver, cls.cust = m.id, driver.id, cu.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def ok(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def balances(self):
        d = clock.today().isoformat()
        tb = self.ok(self.c.get(f"/api/ledger/trial-balance?date_from={d}&date_to={d}", headers=self.h))
        self.assertTrue(tb["balanced"])
        return {a["code"]: Decimal(str(a["balance"])) for a in tb["accounts"]}

    def test_custody_follows_the_door_cash_to_the_piaster(self):
        c, h = self.c, self.h
        c.post("/api/shifts/open", headers=h, json={"branch_id": 1, "opening_cash": 0})
        zero = Decimal("0")
        b0 = self.balances()
        door = self.ok(c.post("/api/sales", headers=h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "collect_at_door": True, "order_type": "delivery",
            "driver_id": self.driver, "customer_address": "12 Nile St", "customer_id": self.cust,
            "items": [{"medicine_id": self.med, "quantity": 1}]}))
        self.assertEqual(Decimal(str(door["total_amount"])), Decimal("40.00"))
        did = door["id"]
        self.ok(c.post(f"/api/sales/{did}/delivery/start", headers=h, json={}))
        self.ok(c.post(f"/api/sales/{did}/delivery/deliver", headers=h, json={"collected_amount": 30}))
        self.ok(c.post(f"/api/sales/{did}/delivery/remit", headers=h, json={"amount": 20}))

        b1 = self.balances()
        delta = lambda k: b1.get(k, zero) - b0.get(k, zero)  # noqa: E731
        self.assertEqual(delta("1050"), Decimal("10.00"), "cash still with the driver")
        self.assertEqual(delta("1100"), Decimal("10.00"), "the short 10.00 is the customer's debt")
        self.assertEqual(delta("1000"), Decimal("20.00"), "cash handed into the drawer")

        self.ok(c.post(f"/api/sales/{did}/delivery/remit", headers=h, json={"amount": 10}))
        b2 = self.balances()
        self.assertEqual(b2.get("1050", zero) - b0.get("1050", zero), Decimal("0.00"), "nothing left with the driver")
        self.assertEqual(b2.get("1000", zero) - b0.get("1000", zero), Decimal("30.00"))

        self.ok(c.post(f"/api/sales/{did}/refund", headers=h, json={"reason": "customer sent it back"}))
        b3 = self.balances()
        for code in ("1000", "1050", "1100"):
            self.assertEqual(b3.get(code, zero) - b0.get(code, zero), Decimal("0.00"), code)


if __name__ == "__main__":
    unittest.main()
