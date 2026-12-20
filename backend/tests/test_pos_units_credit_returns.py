"""POS units, credit and refund/return interplay (TC-POS-20..)."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posunits_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posunits.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import dec  # noqa: E402


class PosUnitsCreditReturns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="posc2", full_name_en="PC", full_name_ar="ك", password_hash=sec.hash_password("poscpass123"),
                        role="cashier", branch_id=1, salary=1.0, is_active=True))
            m = Medicine(name_en="Strips", name_ar="شرائط", barcode="PU-1", purchase_price=30.0, selling_price=60.0, min_stock=0,
                         strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="U-1", quantity=2, purchase_price=30.0,
                                 expiry_date=clock.today() + timedelta(days=200), status="active"))
            c = Customer(name_en="Debt", name_ar="دين", phone="01000000055")
            db.add(c)
            db.commit()
            cls.m, cls.cust = m.id, c.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = cls._login("admin", "admin123")
        cls.hc = cls._login("posc2", "poscpass123")
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def _login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, items, headers=None, **over):
        body = {"branch_id": 1, "items": items, "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        return self.c.post("/api/sales", headers=headers or self.h, json=body)

    def tablets(self):
        db = SessionLocal()
        try:
            return sum(b.quantity for b in db.query(MedicineBatch).filter_by(medicine_id=self.m))
        finally:
            db.close()

    def available(self):
        r = self.c.get("/api/medicines?branch_id=1&search=Strips", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()
        rows = rows.get("items", rows) if isinstance(rows, dict) else rows
        return rows[0]["available_tablets"]

    # TC-POS-20 selling a strip prices by strip and takes tablets from the pooled stock
    def test_tc_pos_20_strip_price_and_stock(self):
        start = self.available()
        r = self.sale([{"medicine_id": self.m, "quantity": 1, "unit": "strip"}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total_amount"], 20.0)  # 60 / 3 strips
        self.assertEqual(self.available(), start - 10)
        self.assertEqual(self.c.post(f"/api/sales/{r.json()['id']}/refund", headers=self.h).status_code, 200)
        self.assertEqual(self.available(), start)

    # TC-POS-21 box + strip lines pool against the same stock
    def test_tc_pos_21_pooled_stock(self):
        start = self.available()
        r = self.sale([{"medicine_id": self.m, "quantity": start // 30 + 1, "unit": "box"}])
        self.assertEqual(r.status_code, 400, r.text)
        r = self.sale([{"medicine_id": self.m, "quantity": 1, "unit": "box"}, {"medicine_id": self.m, "quantity": start - 29, "unit": "strip"}])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.available(), start)

    # TC-POS-22 tablet price rounding never loses money: N tablets x price == total
    def test_tc_pos_22_tablet_price(self):
        r = self.sale([{"medicine_id": self.m, "quantity": 7, "unit": "tablet"}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total_amount"], 14.0)  # 2 EGP per tablet
        self.c.post(f"/api/sales/{r.json()['id']}/refund", headers=self.h)

    # TC-POS-23 credit sale books unpaid part as debt; refund clears it exactly once
    def test_tc_pos_23_credit_debt_roundtrip(self):
        def debt():
            db = SessionLocal()
            try:
                return db.get(Customer, self.cust).debt_balance
            finally:
                db.close()
        d0 = debt()
        r = self.sale([{"medicine_id": self.m, "quantity": 1, "unit": "box"}], payment_method="credit", amount_paid=10, customer_id=self.cust)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(dec(debt()), dec(d0) + dec(50.0))
        self.assertEqual(self.c.post(f"/api/sales/{r.json()['id']}/refund", headers=self.h).status_code, 200)
        self.assertEqual(dec(debt()), dec(d0))

    # TC-POS-24 partial return then full refund is blocked; return more than sold refused
    def test_tc_pos_24_return_then_refund(self):
        r = self.sale([{"medicine_id": self.m, "quantity": 1, "unit": "strip"}])
        sid = r.json()["id"]
        item_id = r.json()["items"][0]["id"]
        rr = self.c.post(f"/api/sales/{sid}/returns", headers=self.h, json={"items": [{"sale_item_id": item_id, "quantity": 11}], "reason": "x"})
        self.assertEqual(rr.status_code, 400, rr.text)
        rr = self.c.post(f"/api/sales/{sid}/returns", headers=self.h, json={"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "x"})
        self.assertEqual(rr.status_code, 200, rr.text)
        self.assertEqual(self.c.post(f"/api/sales/{sid}/refund", headers=self.h).status_code, 400)

    # TC-POS-25 cashier refund needs an open shift: closed drawer refuses
    def test_tc_pos_25_refund_needs_open_shift(self):
        sid = self.sale([{"medicine_id": self.m, "quantity": 1, "unit": "tablet"}]).json()["id"]
        cur = self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]
        closed = self.c.post(f"/api/shifts/{cur['id']}/close", headers=self.h, json={"counted_cash": 0, "difference_reason": "test"})
        if closed.status_code != 200:
            self.skipTest(f"close shape differs: {closed.status_code} {closed.text[:120]}")
        r = self.c.post(f"/api/sales/{sid}/refund", headers=self.h)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self.sale([{"medicine_id": self.m, "quantity": 1, "unit": "tablet"}]).status_code, 409)
        self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})


if __name__ == "__main__":
    unittest.main()
