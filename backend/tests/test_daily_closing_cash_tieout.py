"""One shift, every cash path, hand-computed: the day's recorded cash and the drawer's expected cash must both be the
figure worked out here on paper, to the piaster, and agree with each other.

Opening 500.00. A medicine at 40.00 (no tax).
  + 80.00  cash sale, 2 boxes
  + 25.00  pay-at-the-door sale of 40.00: the driver brings 25.00 of it to the drawer (15.00 stays with him)
  + 10.00  credit sale of 40.00 with 10.00 paid down (30.00 becomes the customer's debt)
  + 15.00  cash collected on that debt
  - 40.00  one box of the cash sale returned in cash
  - 20.00  cash expense
  - 12.50  cash supplier payment
  = 57.50 recorded for the day, 557.50 expected in the drawer."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closing_tieout_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 't.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, MedicineBatch, Shift, ShiftMember, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402
from datetime import timedelta  # noqa: E402


class ClosingCashTieOut(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            m = Medicine(name_en="Tie Out", name_ar="تعادل", barcode="TIE1", purchase_price=10, selling_price=40,
                         min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="T-1", quantity=100, purchase_price=10,
                                 expiry_date=clock.today() + timedelta(days=400)))
            drv = User(username="tiedrv", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            driver = Driver(name="tiedrv", phone="01000000077", user_id=drv.id, is_active=True)
            cu = Customer(name_en="Tie Payer", name_ar="دافع", phone="01000000066", address="12 Nile St")
            sup = Supplier(name_en="Tie Supplier", name_ar="مورد", balance_due=100)
            db.add_all([driver, cu, sup])
            db.commit()
            cls.med, cls.driver, cls.cust, cls.sup = m.id, driver.id, cu.id, sup.id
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

    def test_every_cash_path_ties_to_the_hand_computed_figure(self):
        c, h = self.c, self.h
        before = self.ok(c.get("/api/finance/daily-closing", headers=h, params={"day": clock.today().isoformat()}))["reconciliation"]
        shift = self.ok(c.get("/api/shifts/current", headers=h, params={"branch_id": 1})).get("shift")
        if shift:  # the other test already opened the drawer: close it so this one starts from 500.00
            self.ok(c.post(f"/api/shifts/{shift['id']}/close", headers=h, json={"counted_cash": 0, "difference_reason": "reset", "notes": ""}))
        shift = self.ok(c.post("/api/shifts/open", headers=h, json={"branch_id": 1, "opening_cash": 500}))
        cash = self.ok(c.post("/api/sales", headers=h, json={"branch_id": 1, "payment_method": "cash", "amount_paid": 80,
                                                          "items": [{"medicine_id": self.med, "quantity": 2}]}))
        self.assertEqual(Decimal(str(cash["total_amount"])), Decimal("80.00"))
        door = self.ok(c.post("/api/sales", headers=h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "collect_at_door": True, "order_type": "delivery",
            "driver_id": self.driver, "customer_address": "12 Nile St", "customer_id": self.cust,
            "items": [{"medicine_id": self.med, "quantity": 1}]}))
        self.assertEqual(Decimal(str(door["total_amount"])), Decimal("40.00"))
        did = door["id"]
        self.ok(c.post(f"/api/sales/{did}/delivery/start", headers=h, json={}))
        self.ok(c.post(f"/api/sales/{did}/delivery/deliver", headers=h, json={"collected_amount": 40}))
        self.ok(c.post(f"/api/sales/{did}/delivery/remit", headers=h, json={"amount": 25}))
        credit = self.ok(c.post("/api/sales", headers=h, json={
            "branch_id": 1, "payment_method": "credit", "amount_paid": 10, "customer_id": self.cust,
            "items": [{"medicine_id": self.med, "quantity": 1}]}))
        self.assertEqual(Decimal(str(credit["total_amount"])), Decimal("40.00"))
        self.ok(c.post(f"/api/customers/{self.cust}/payments", headers=h, json={"branch_id": 1, "amount": 15, "method": "cash"}))
        item = cash["items"][0]
        self.ok(c.post(f"/api/sales/{cash['id']}/returns", headers=h,
                       json={"items": [{"sale_item_id": item["id"], "quantity": 1}], "refund_method": "cash"}))
        self.ok(c.post("/api/finance/expenses", headers=h, json={"branch_id": 1, "category": "other", "description": "tie",
                                                               "amount": 20, "payment_method": "cash"}))
        self.ok(c.post("/api/suppliers/payments", headers=h, json={"supplier_id": self.sup, "amount": 12.5,
                                                                   "payment_method": "cash", "branch_id": 1}))

        day = self.ok(c.get("/api/finance/daily-closing", headers=h, params={"day": clock.today().isoformat()}))
        rec = day["reconciliation"]
        self.assertEqual(Decimal(str(rec["net_cash_recorded"])) - Decimal(str(before["net_cash_recorded"])), Decimal("57.50"))
        db = SessionLocal()
        try:
            expected = Decimal(str(shift_figures(db, db.get(Shift, shift["id"]))["expected_cash"]))
        finally:
            db.close()
        self.assertEqual(expected, Decimal("557.50"))

    def test_a_short_door_collection_refunded_in_full_hands_back_only_what_was_paid(self):
        """A 40.00 door sale: the driver collects 30.00 and remits all 30.00; 10.00 becomes the customer's debt.
        Refunded in full, the customer gets his 30.00 back from the drawer and the 10.00 debt is cancelled."""
        c, h = self.c, self.h
        c.post("/api/shifts/open", headers=h, json={"branch_id": 1, "opening_cash": 0})  # 400 when one is already open
        db = SessionLocal()
        try:
            debt0 = Decimal(str(db.get(Customer, self.cust).debt_balance))
        finally:
            db.close()
        before = self.ok(c.get("/api/finance/daily-closing", headers=h, params={"day": clock.today().isoformat()}))["reconciliation"]
        door = self.ok(c.post("/api/sales", headers=h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "collect_at_door": True, "order_type": "delivery",
            "driver_id": self.driver, "customer_address": "12 Nile St", "customer_id": self.cust,
            "items": [{"medicine_id": self.med, "quantity": 1}]}))
        did = door["id"]
        self.ok(c.post(f"/api/sales/{did}/delivery/start", headers=h, json={}))
        self.ok(c.post(f"/api/sales/{did}/delivery/deliver", headers=h, json={"collected_amount": 30}))
        self.ok(c.post(f"/api/sales/{did}/delivery/remit", headers=h, json={"amount": 30}))
        db = SessionLocal()
        try:
            self.assertEqual(Decimal(str(db.get(Customer, self.cust).debt_balance)) - debt0, Decimal("10.00"))
        finally:
            db.close()
        self.ok(c.post(f"/api/sales/{did}/refund", headers=h, json={"reason": "customer sent it back"}))
        db = SessionLocal()
        try:
            self.assertEqual(Decimal(str(db.get(Customer, self.cust).debt_balance)) - debt0, Decimal("0.00"))
        finally:
            db.close()
        after = self.ok(c.get("/api/finance/daily-closing", headers=h, params={"day": clock.today().isoformat()}))["reconciliation"]
        # +30.00 remitted, -30.00 handed back: the day's cash did not move
        self.assertEqual(Decimal(str(after["net_cash_recorded"])) - Decimal(str(before["net_cash_recorded"])), Decimal("0.00"))


if __name__ == "__main__":
    unittest.main()
