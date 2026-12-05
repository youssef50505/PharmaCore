"""The day's closing names the cash still with the drivers: a pay-at-the-door order delivered by the end of the day,
minus what was handed into a drawer by then. Hand-computed: 40.00 collected and 25.00 remitted leaves 15.00; a second
order collected short at 30.00 with nothing remitted leaves 30.00; the day shows 45.00 more than before, a later
remittance does not rewrite an earlier day, and it appears on the exported sheet."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drivers_hold_"))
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
from app.modules.pos.daily_closing_service import closing_export_rows  # noqa: E402


class DriversHoldCash(unittest.TestCase):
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
                         min_stock=0, strips_per_box=1, tablets_per_strip=1)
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

    def ok(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def closing(self, day=None):
        return self.ok(self.c.get("/api/finance/daily-closing", headers=self.h, params={"day": (day or clock.today()).isoformat()}))

    def door_order(self):
        return self.ok(self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "collect_at_door": True, "order_type": "delivery",
            "driver_id": self.driver, "customer_address": "12 Nile St", "customer_id": self.cust,
            "items": [{"medicine_id": self.med, "quantity": 1}]}))["id"]

    def test_the_closing_names_the_cash_still_with_the_drivers(self):
        c, h = self.c, self.h
        c.post("/api/shifts/open", headers=h, json={"branch_id": 1, "opening_cash": 0})
        before = Decimal(str(self.closing()["reconciliation"].get("cash_with_drivers", 0)))
        a, b = self.door_order(), self.door_order()
        for sid, got in ((a, 40), (b, 30)):
            self.ok(c.post(f"/api/sales/{sid}/delivery/start", headers=h, json={}))
            self.ok(c.post(f"/api/sales/{sid}/delivery/deliver", headers=h, json={"collected_amount": got}))
        self.ok(c.post(f"/api/sales/{a}/delivery/remit", headers=h, json={"amount": 25}))
        day = self.closing()
        self.assertEqual(Decimal(str(day["reconciliation"]["cash_with_drivers"])) - before, Decimal("45.00"))
        self.ok(c.post(f"/api/sales/{a}/delivery/remit", headers=h, json={"amount": 15}))
        self.assertEqual(Decimal(str(self.closing()["reconciliation"]["cash_with_drivers"])) - before, Decimal("30.00"))
        # an earlier day is not rewritten by today's remittance
        yesterday = clock.today() - timedelta(days=1)
        self.assertEqual(Decimal(str(self.closing(yesterday)["reconciliation"]["cash_with_drivers"])), before)
        rows = closing_export_rows(self.closing(), False)
        self.assertIn("Cash still with delivery drivers", [r[0] for r in rows])


if __name__ == "__main__":
    unittest.main()
