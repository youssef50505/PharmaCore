"""Writes that could still change a month the owner closed. A month is worked (a sale, a part-received PO, a fully
received PO, an opening balance for a supplier), then closed. Every attempt below is refused with 409 `period_closed`,
the message tells the owner what to do, and the month's trial balance is exactly what it was before.
Today-dated writes (returns, supplier payments, customer payments) cannot reach a closed month and are checked to leave
it alone. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closed_ledger_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ClosedMonthLedgerWrites(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        today = clock.today()
        prev = today.replace(day=1) - timedelta(days=1)
        cls.month = f"{prev.year:04d}-{prev.month:02d}"
        cls.first, cls.last = f"{cls.month}-01", prev.isoformat()
        worked = datetime(prev.year, prev.month, 20, 12, 0)
        expiry = (today + timedelta(days=400)).isoformat()
        db = SessionLocal()
        try:
            m = Medicine(name_en="Closed Ledger", name_ar="قفل", barcode="CLW1", purchase_price=10, selling_price=30,
                         min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="CL-1", quantity=100, purchase_price=10,
                                 expiry_date=today + timedelta(days=400)))
            db.commit()
            cls.med = m.id
        finally:
            db.close()
        cls.sup = cls.ok(cls.c.post("/api/suppliers", headers=cls.h, json={"name_en": "CL Supplier", "name_ar": "مورد"}))["id"]

        def order(qty):
            pid = cls.ok(cls.c.post("/api/purchases", headers=cls.h, json={
                "supplier_id": cls.sup, "branch_id": 1, "items": [{"medicine_id": cls.med, "quantity_ordered": qty, "unit_cost": 10}]}))["id"]
            item = next(p for p in cls.c.get("/api/purchases", headers=cls.h).json() if p["id"] == pid)["items"][0]["id"]
            return pid, item

        cls.expiry = expiry
        with mock.patch("app.core.clock.now", return_value=worked):
            sid = cls.ok(cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}))["id"]
            cls.sale = cls.ok(cls.c.post("/api/sales", headers=cls.h, json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "items": [{"medicine_id": cls.med, "quantity": 3}]}))
            cls.partial, cls.partial_item = order(10)
            cls.ok(cls.receive(cls.partial, cls.partial_item, 5, "CL-A"))
            cls.full, full_item = order(4)
            cls.ok(cls.receive(cls.full, full_item, 4, "CL-B"))
            cls.ok(cls.c.post("/api/ledger/opening-balances/parties", headers=cls.h, json={
                "as_of": f"{cls.month}-01", "suppliers": [{"id": cls.sup, "amount": 50}], "customers": []}))
            cls.ok(cls.c.post(f"/api/shifts/{sid}/close", headers=cls.h,
                              json={"counted_cash": 130.0, "difference_reason": "short at close", "notes": ""}))
        cls.ok(cls.c.post(f"/api/ledger/periods/{cls.month}/close", headers=cls.h, json={"note": "month end"}))
        cls.before = cls.tb()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def ok(cls, r):
        assert r.status_code == 200, (r.status_code, r.text[:300])
        return r.json()

    @classmethod
    def receive(cls, po, item, qty, batch):
        return cls.c.post(f"/api/purchases/{po}/receive", headers=cls.h, json={"items": [{
            "item_id": item, "quantity_received": qty, "batch_number": batch, "expiry_date": cls.expiry}]})

    @classmethod
    def tb(cls):
        return json.dumps(cls.ok(cls.c.get(f"/api/ledger/trial-balance?date_from={cls.first}&date_to={cls.last}", headers=cls.h)), sort_keys=True)

    def refused(self, r, words):
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        self.assertIn(words, r.json()["detail"])
        self.assertEqual(self.tb(), self.before, "the closed month moved")

    def test_the_rest_of_a_part_received_order_cannot_be_recorded_into_a_closed_first_receipt(self):
        r = self.receive(self.partial, self.partial_item, 5, "CL-A2")
        self.refused(r, "The owner can reopen it to record this receipt")

    def test_an_order_received_in_a_closed_month_cannot_be_cancelled(self):
        r = self.c.post(f"/api/purchases/{self.full}/cancel", headers=self.h)
        self.refused(r, "The owner can reopen it to cancel this order")

    def test_opening_balances_cannot_be_saved_into_or_over_a_closed_month(self):
        r = self.c.put("/api/ledger/opening-balances", headers=self.h, json={"as_of": f"{self.month}-10", "cash": 500})
        self.refused(r, "accounting month is closed")
        # on a date after the month, while the current opening still sits in the closed month
        r = self.c.put("/api/ledger/opening-balances", headers=self.h, json={"as_of": clock.today().isoformat(), "cash": 500})
        self.refused(r, "accounting month is closed")

    def test_party_openings_and_their_correction_cannot_touch_a_closed_month(self):
        r = self.c.post("/api/ledger/opening-balances/parties", headers=self.h, json={
            "as_of": f"{self.month}-01", "suppliers": [{"id": self.sup, "amount": 70}], "customers": []})
        self.refused(r, "accounting month is closed")
        r = self.c.post("/api/ledger/opening-balances/parties/correct", headers=self.h,
                        json={"kind": "supplier", "party_id": self.sup, "amount": 70, "reason": "typed wrong"})
        self.refused(r, "accounting month is closed")

    def test_a_stock_adjustment_cannot_be_booked_into_a_closed_month(self):
        """A shelf correction books its own ledger entry, so a closed month must refuse it before anything moves (#2145 G7)."""
        db = SessionLocal()
        try:
            batch = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med,
                                                   MedicineBatch.status == "active").first().id
        finally:
            db.close()
        worked = datetime(int(self.month[:4]), int(self.month[5:7]), 20, 12, 0)
        with mock.patch("app.core.clock.now", return_value=worked):
            r = self.c.post("/api/inventory/adjust", headers=self.h, json={
                "medicine_id": self.med, "batch_id": batch, "branch_id": 1, "movement_type": "damage",
                "quantity": 2, "reason": "broken in transit"})
        self.refused(r, "The owner can reopen it to record it")

    def test_writes_dated_today_leave_a_closed_month_alone(self):
        c, h = self.c, self.h
        self.ok(c.post("/api/shifts/open", headers=h, json={"branch_id": 1, "opening_cash": 100}))
        item = self.sale["items"][0]["id"]
        self.ok(c.post(f"/api/sales/{self.sale['id']}/returns", headers=h,
                       json={"items": [{"sale_item_id": item, "quantity": 1}], "refund_method": "cash"}))
        self.ok(c.post("/api/suppliers/payments", headers=h, json={
            "supplier_id": self.sup, "purchase_order_id": self.full, "amount": 10, "payment_method": "cash", "branch_id": 1}))
        self.assertEqual(self.tb(), self.before)


if __name__ == "__main__":
    unittest.main()
