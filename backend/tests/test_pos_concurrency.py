"""Two terminals at once: the last box can be sold only once, and concurrent credit sales and debt
payments on one customer must add up exactly (no lost update on the balance). HTTP level, threading
burst like tests/test_double_submit.py. The allocation-level race is covered by
tests/test_fefo_allocation_race.py; double shift close by tests/test_double_submit.py.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posrace_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posrace.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import D  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def burst(fn, n=6):
    out = []
    ts = [threading.Thread(target=lambda: out.append(fn())) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


class PosConcurrencyTests(unittest.TestCase):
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
        cls.h = login(cls.c, "admin", "admin123")
        cls.h2 = login(cls.c, "pharmacist", "pharma123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def ensure_shift(self):
        if self.c.get("/api/shifts/current", headers=self.h).json().get("shift") is None:
            r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
            self.assertEqual(r.status_code, 200, r.text)

    def mk_med(self, name, boxes, price=25):
        db = SessionLocal()
        try:
            m = Medicine(name_en=name, name_ar=name, barcode=f"RACE-{name}", purchase_price=10, selling_price=price,
                         min_stock=0, strips_per_box=2, tablets_per_strip=5)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"R-{name}", quantity=boxes,
                                 purchase_price=10, expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            return m.id
        finally:
            db.close()

    def stock(self, med):
        db = SessionLocal()
        try:
            return sum(b.quantity for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).all())
        finally:
            db.close()

    def test_two_terminals_cannot_sell_the_last_box_twice(self):
        med = self.mk_med("LastBox", 1)
        self.ensure_shift()
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": med, "quantity": 1}]}
        res = burst(lambda: self.c.post("/api/sales", headers=self.h, json=body), n=4)
        res += burst(lambda: self.c.post("/api/sales", headers=self.h2, json=body), n=4)
        wins = [x for x in res if x.status_code == 200]
        losses = [x for x in res if x.status_code != 200]
        self.assertEqual(len(wins), 1, [x.text for x in res])  # exactly one terminal gets the box
        for x in losses:
            self.assertIn(x.status_code, (400, 409, 422), x.text)
        self.assertEqual(self.stock(med), 0)  # sold once: zero left, never negative
        db = SessionLocal()
        try:
            from app.models import SaleItem
            sold = sum(i.quantity for i in db.query(SaleItem).filter(SaleItem.medicine_id == med).all())
            self.assertEqual(sold, 1)
        finally:
            db.close()

    def test_concurrent_credit_sales_and_payments_add_up_exactly(self):
        med = self.mk_med("CreditRace", 60)
        self.ensure_shift()
        r = self.c.post("/api/customers", headers=self.h,
                        json={"name_en": "Race Cust", "phone": "01400001234", "address": "1 Race St"})
        self.assertEqual(r.status_code, 200, r.text)
        cid = r.json()["id"]
        n_sales, pay_amount, n_pays = 8, 25, 4
        sale = lambda: self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": cid, "payment_method": "credit", "amount_paid": 0,
            "items": [{"medicine_id": med, "quantity": 1}]})
        pay = lambda: self.c.post(f"/api/customers/{cid}/payments", headers=self.h,
                                  json={"amount": pay_amount, "method": "cash", "branch_id": 1})
        res = burst(sale, n_sales) + burst(pay, n_pays)
        oks = [x for x in res if x.status_code == 200]
        self.assertEqual(len(oks), n_sales + n_pays, [x.text for x in res])
        sold_total = sum(D(x.json()["total_amount"]) for x in oks if "total_amount" in x.json())
        expected_debt = sold_total - D(pay_amount) * n_pays
        db = SessionLocal()
        try:
            c = db.get(Customer, cid)
            # every sold box and every payment landed exactly once
            self.assertAlmostEqual(float(c.debt_balance), float(expected_debt), places=2)
        finally:
            db.close()
        self.assertEqual(self.stock(med), 60 - n_sales)


if __name__ == "__main__":
    unittest.main()
