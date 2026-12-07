"""POS checkout test matrix (TC-POS-01..): cart validation, stock, FEFO, discount caps, tax, wallet fee, change,
loyalty, idempotency, refund and listing. Each test names its case id so the QA sheet can map to it."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posmatrix_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posmatrix.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _med(db, name, price, **kw):
    m = Medicine(name_en=name, name_ar=name, barcode=f"PM-{name}", purchase_price=price / 2, selling_price=price, min_stock=0,
                  # A taxable item, said out loud: the catalogue default is exempt, and this file prices at
                  # whatever rate each test sets, so its medicine has to follow that rate.
                  tax_treatment="shop", tax_reason_code="shop_default", **kw)
    db.add(m)
    db.flush()
    return m


def _batch(db, med, qty, days, no, branch=1):
    b = MedicineBatch(medicine_id=med.id, branch_id=branch, batch_number=no, quantity=qty, purchase_price=med.purchase_price,
                      expiry_date=clock.today() + timedelta(days=days), status="active")
    db.add(b)
    db.flush()
    return b


class PosCheckoutMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="posc", full_name_en="PC", full_name_ar="ك", password_hash=sec.hash_password("poscpass123"),
                        role="cashier", branch_id=1, salary=1.0, is_active=True))
            a = _med(db, "A100", 100.0)
            f = _med(db, "FEFO", 10.0)
            dead = _med(db, "DEAD", 10.0)
            off = _med(db, "OFF", 10.0)
            _batch(db, a, 500, 300, "A-1")
            _batch(db, f, 2, 50, "F-late")  # inserted first, expires later
            _batch(db, f, 2, 20, "F-early")
            _batch(db, dead, 5, -5, "D-1")
            _batch(db, off, 5, 100, "O-1")
            off.is_active = False
            cust = Customer(name_en="Pts", name_ar="نقاط", phone="01000000077", loyalty_points=10)
            db.add(cust)
            db.commit()
            cls.a, cls.f, cls.dead, cls.off, cls.cust = a.id, f.id, dead.id, off.id, cust.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = cls._login("admin", "admin123")
        # This file prices at a zero rate on purpose: it measures POS mechanics, not the shop's VAT setting, so it
        # pins the rate instead of inheriting it from the seed (a seed change must not re-price these assertions).
        assert cls.c.put("/api/settings", headers=cls.h, json={"settings": {"tax_rate": "0"}}).status_code == 200
        cls.hp = cls._login("pharmacist", "pharma123")
        cls.hc = cls._login("posc", "poscpass123")
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def _login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rate(self, value):
        """The shop's recorded rate, set by the test that needs it: no test inherits the one before it."""
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"tax_rate": str(value)}})
        self.assertEqual(r.status_code, 200, r.text)

    def sale(self, items=None, h=None, headers=None, **over):
        body = {"branch_id": 1, "items": items if items is not None else [{"medicine_id": self.a, "quantity": 1}],
                "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        return self.c.post("/api/sales", headers=headers or h or self.h, json=body)

    def stock(self, mid):
        db = SessionLocal()
        try:
            return sum(b.quantity for b in db.query(MedicineBatch).filter_by(medicine_id=mid, branch_id=1))
        finally:
            db.close()

    def batch_qty(self, mid):
        db = SessionLocal()
        try:
            return {b.batch_number: b.quantity for b in db.query(MedicineBatch).filter_by(medicine_id=mid)}
        finally:
            db.close()

    # TC-POS-01 cart validation
    def test_tc_pos_01_cart_validation(self):
        self.assertEqual(self.sale(items=[]).status_code, 400)
        for q in (0, -1, 100_001):
            self.assertEqual(self.sale(items=[{"medicine_id": self.a, "quantity": q}]).status_code, 422, q)
        self.assertEqual(self.sale(items=[{"medicine_id": self.a, "quantity": 1, "discount_amount": -5}]).status_code, 422)
        self.assertEqual(self.sale(discount_amount=-1).status_code, 422)
        self.assertEqual(self.sale(tax_rate=-1).status_code, 422)
        self.assertEqual(self.sale(tax_rate=101).status_code, 422)
        self.assertEqual(self.sale(amount_paid=-1).status_code, 422)
        self.assertEqual(self.sale(items=[{"medicine_id": self.a, "quantity": 1}] * 2).status_code, 400)
        self.assertEqual(self.sale(items=[{"medicine_id": self.a, "quantity": 1, "unit": "pallet"}]).status_code, 400)

    # TC-POS-02 unknown / inactive / expired medicine
    def test_tc_pos_02_unsellable_medicines(self):
        self.assertEqual(self.sale(items=[{"medicine_id": 999999, "quantity": 1}]).status_code, 404)
        self.assertEqual(self.sale(items=[{"medicine_id": self.off, "quantity": 1}]).status_code, 404)
        before = self.stock(self.dead)
        r = self.sale(items=[{"medicine_id": self.dead, "quantity": 1}])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.stock(self.dead), before)

    # TC-POS-03 FEFO takes the earliest expiry first and spans batches
    def test_tc_pos_03_fefo_order(self):
        r = self.sale(items=[{"medicine_id": self.f, "quantity": 3}])
        self.assertEqual(r.status_code, 200, r.text)
        q = self.batch_qty(self.f)
        self.assertEqual((q["F-early"], q["F-late"]), (0, 1))
        # refund puts the boxes back where they came from
        rr = self.c.post(f"/api/sales/{r.json()['id']}/refund", headers=self.h)
        self.assertEqual(rr.status_code, 200, rr.text)
        q = self.batch_qty(self.f)
        self.assertEqual((q["F-early"], q["F-late"]), (2, 2))

    # TC-POS-04 oversell refused and stock untouched
    def test_tc_pos_04_oversell(self):
        before = self.stock(self.a)
        n = self._count()
        r = self.sale(items=[{"medicine_id": self.a, "quantity": before + 1}])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.stock(self.a), before)
        self.assertEqual(self._count(), n)

    def _count(self):
        db = SessionLocal()
        try:
            return db.query(Sale).count()
        finally:
            db.close()

    # TC-POS-05 tax, change and rounding
    def test_tc_pos_05_tax_and_change(self):
        self.rate(14)
        self.addCleanup(self.rate, 0)
        r = self.sale(tax_rate=14, amount_paid=150)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["total_amount"], 114.0)
        self.assertEqual(j["tax_amount"], 14.0)
        self.assertEqual(j["change_amount"], 36.0)
        self.assertEqual(self.sale(tax_rate=14, amount_paid=113.99).status_code, 400)
        r = self.sale(items=[{"medicine_id": self.a, "quantity": 3}], tax_rate=14, amount_paid=342)
        self.assertEqual(r.json()["total_amount"], 342.0)

    # TC-POS-06 discount caps: cashier 10%, pharmacist 20%, admin above; item + invoice discounts add up
    def test_tc_pos_06_discount_caps(self):
        self.assertEqual(self.sale(headers=self.hc, discount_amount=10).status_code, 200)
        self.assertEqual(self.sale(headers=self.hc, discount_amount=10.01).status_code, 403)
        r = self.sale(headers=self.hc, discount_amount=6, items=[{"medicine_id": self.a, "quantity": 1, "discount_amount": 5}])
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.sale(headers=self.hp, discount_amount=20).status_code, 200)
        self.assertEqual(self.sale(headers=self.hp, discount_amount=20.01).status_code, 403)
        self.assertEqual(self.sale(discount_amount=50).status_code, 200)
        self.assertEqual(self.sale(discount_amount=100.01).status_code, 400)
        self.assertEqual(self.sale(items=[{"medicine_id": self.a, "quantity": 1, "discount_amount": 100.01}]).status_code, 400)

    # TC-POS-07 wallet fee on top, paid in full required
    def test_tc_pos_07_wallet_fee(self):
        self.rate(14)
        self.addCleanup(self.rate, 0)
        self.assertEqual(self.sale(payment_method="wallet", amount_paid=114, tax_rate=14).status_code, 400)
        r = self.sale(payment_method="wallet", amount_paid=115.14, tax_rate=14)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["wallet_fee"], 1.14)
        self.assertEqual(r.json()["change_amount"], 0.0)

    # TC-POS-08 split tender must cover the bill; unknown legs refused
    def test_tc_pos_08_split_payment(self):
        self.rate(14)
        self.addCleanup(self.rate, 0)
        self.assertEqual(self.sale(payments=[{"method": "cash", "amount": 60}, {"method": "card", "amount": 39}],
                                   tax_rate=14).status_code, 400)
        self.assertEqual(self.sale(payments=[{"method": "bitcoin", "amount": 100}], tax_rate=14).status_code, 400)
        self.assertEqual(self.sale(payments=[{"method": "credit", "amount": 100}], tax_rate=14).status_code, 400)
        r = self.sale(payments=[{"method": "cash", "amount": 60}, {"method": "card", "amount": 54}], tax_rate=14)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["change_amount"], 0.0)

    # TC-POS-09 loyalty: earn per 20 EGP, redeem 0.5 EGP per point, refund reverses both
    def test_tc_pos_09_loyalty_roundtrip(self):
        def pts():
            db = SessionLocal()
            try:
                return db.get(Customer, self.cust).loyalty_points
            finally:
                db.close()
        self.rate(14)
        self.addCleanup(self.rate, 0)
        start = pts()
        self.assertEqual(self.sale(customer_id=self.cust, redeem_loyalty_points=start + 1,
                                   tax_rate=14).status_code, 400)
        r = self.sale(customer_id=self.cust, redeem_loyalty_points=10, tax_rate=14)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["total_amount"], 108.30)
        self.assertEqual(pts(), start - 10 + 5)  # 108.30 // 20 = 5 earned
        self.assertEqual(self.c.post(f"/api/sales/{j['id']}/refund", headers=self.h).status_code, 200)
        self.assertEqual(pts(), start)

    # TC-POS-10 retry with the same key makes one sale and one stock deduction
    def test_tc_pos_10_idempotent_retry(self):
        before = self.stock(self.a)
        r1 = self.sale(idempotency_key="pm-key-1")
        r2 = self.sale(idempotency_key="pm-key-1")
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(self.stock(self.a), before - 1)
        r3 = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "pm-key-2"},
                         json={"branch_id": 1, "items": [{"medicine_id": self.a, "quantity": 1}], "payment_method": "cash", "amount_paid": 114})
        r4 = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "pm-key-2"},
                         json={"branch_id": 1, "items": [{"medicine_id": self.a, "quantity": 1}], "payment_method": "cash", "amount_paid": 114})
        self.assertEqual(r3.json()["id"], r4.json()["id"])

    # TC-POS-11 refund: stock back once, second refund refused, status list filters
    def test_tc_pos_11_refund_once(self):
        before = self.stock(self.a)
        sid = self.sale(items=[{"medicine_id": self.a, "quantity": 4}]).json()["id"]
        self.assertEqual(self.stock(self.a), before - 4)
        self.assertEqual(self.c.post(f"/api/sales/{sid}/refund", headers=self.h).status_code, 200)
        self.assertEqual(self.stock(self.a), before)
        r = self.c.post(f"/api/sales/{sid}/refund", headers=self.h)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.stock(self.a), before)
        self.assertEqual(self.c.post("/api/sales/9999999/refund", headers=self.h).status_code, 404)
        rows = self.c.get("/api/sales?branch_id=1&status=refunded&limit=200", headers=self.h).json()
        self.assertIn(sid, [x["id"] for x in rows])
        self.assertTrue(all(x["status"] == "refunded" for x in rows))

    # TC-POS-12 history paging and total header
    def test_tc_pos_12_history_paging(self):
        for _ in range(3):
            self.sale()
        r = self.c.get("/api/sales?branch_id=1&limit=2&offset=0", headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.json()), 2)
        self.assertGreaterEqual(int(r.headers["X-Total-Count"]), 3)
        ids0 = [x["id"] for x in r.json()]
        ids1 = [x["id"] for x in self.c.get("/api/sales?branch_id=1&limit=2&offset=2", headers=self.h).json()]
        self.assertFalse(set(ids0) & set(ids1))
        self.assertEqual(self.c.get("/api/sales?limit=0", headers=self.h).status_code, 422)
        self.assertEqual(self.c.get("/api/sales?limit=201", headers=self.h).status_code, 422)

    # TC-POS-13 receipt PDF
    def test_tc_pos_13_receipt_pdf(self):
        sid = self.sale().json()["id"]
        r = self.c.get(f"/api/sales/{sid}/receipt/pdf", headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertEqual(self.c.get("/api/sales/9999999/receipt/pdf", headers=self.h).status_code, 404)

    # TC-POS-14 unauthenticated
    def test_tc_pos_14_auth_required(self):
        self.assertEqual(self.c.post("/api/sales", json={"branch_id": 1, "items": [], "amount_paid": 0}).status_code, 401)
        self.assertEqual(self.c.get("/api/sales").status_code, 401)
        self.assertEqual(self.c.post("/api/sales/1/refund").status_code, 401)


if __name__ == "__main__":
    unittest.main()
