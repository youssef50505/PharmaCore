"""POS edge and negative cases: empty cart, extreme quantities, expiry and stock boundaries, duplicate and concurrent
submits, oversized text fields, return and refund limits.

Test plan (ID, case, expected):
  E01 empty cart                            -> 400 sale_cart_empty, nothing written
  E02 quantity 0 / negative / over cap      -> 422, nothing written
  E03 quantity above stock                  -> 400 stock_insufficient, stock unchanged
  E04 batch expired yesterday               -> refused
  E05 batch expiring today                  -> refused (sellable only while expiry is after today)
  E06 batch expiring tomorrow               -> sold
  E07 quarantined batch / zero-quantity     -> refused
  E08 inactive medicine, unknown medicine   -> 404 medicine_not_found
  E09 same medicine and unit twice          -> 400 sale_duplicate_line
  E10 unknown unit                          -> 4xx, never 500
  E11 second line out of stock              -> whole sale refused, first line's stock untouched
  E12 two cashiers race for the last box    -> exactly one sale, stock never negative
  E13 same idempotency key twice            -> one sale, same invoice replayed
  E14 same key, different cart              -> 422 idempotency_key_reused
  E15 notes too long -> 422 (database error on PostgreSQL otherwise); name/phone/address are cut
  E16 item discount equal to the line       -> free line allowed, total 0
  E17 payment below total                   -> 400 payment_insufficient, stock unchanged
  E18 return more than sold / twice / zero  -> 400 / 422
  E19 refund twice                          -> second refused, stock restored once
  E20 return on a refunded sale             -> refused
  E21 whitespace-only idempotency key       -> treated as no key
  E22-E24 return invoice: long / blank batch number, expiry today -> 422 / reuses existing batch / 400
  E25 box + strip + tablet pooled stock     -> refused past the pool, sells to exactly zero
  E26 return invoice with no prior sale     -> 409
  E27-E28 discount cap boundary (10% cashier), discount above value -> 403 / 400
  E29 loyalty points above balance / above invoice value -> 400, balance untouched
  E30 credit sale refund clears the unpaid debt only
  E31 split tender short by 0.01, credit leg, zero / negative leg -> refused
  E32-E34 concurrent refunds, returns and same-key submits -> one winner, stock exact
  E35 tax rate bounds                       -> 422 outside 0..100
"""
import os
import sys
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posedge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PosEdgeCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="edgecashier", full_name_en="Edge Cashier", full_name_ar="كاشير", password_hash=sec.hash_password("cash12345"),
                        role="cashier", branch_id=1, salary=1.0, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/auth/login", json={"username": "edgecashier", "password": "cash12345"})
        cls.hc = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cur = cls.c.get("/api/shifts/current?branch_id=1", headers=cls.h).json()
        if cur.get("shift") is None:
            cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    _n = 0

    def make_med(self, batches, **kw):
        """A fresh medicine with the given [(qty, expiry_date, status)] batches in branch 1."""
        type(self)._n += 1
        n = type(self)._n
        db = SessionLocal()
        try:
            med = Medicine(name_en=f"Edge Med {n}", name_ar=f"دواء {n}", barcode=f"EDGE-{n}", purchase_price=5.0,
                           selling_price=10.0, min_stock=0, **kw)
            db.add(med)
            db.flush()
            for i, (qty, exp, status) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"E{n}-{i}", quantity=qty,
                                     purchase_price=5.0, expiry_date=exp, status=status))
            db.commit()
            return med.id
        finally:
            db.close()

    def stock(self, med_id):
        db = SessionLocal()
        try:
            return sum(b.quantity for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med_id).all())
        finally:
            db.close()

    def sales_count(self):
        db = SessionLocal()
        try:
            return db.query(Sale).count()
        finally:
            db.close()

    def sell(self, med_id, qty=1, headers=None, **over):
        body = {"branch_id": 1, "items": [{"medicine_id": med_id, "quantity": qty}], "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        return self.c.post("/api/sales", headers=headers or self.h, json=body)

    FUTURE = clock.today() + timedelta(days=200)

    def test_e01_empty_cart(self):
        before = self.sales_count()
        r = self.sell(1, items=[])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "sale_cart_empty")
        self.assertEqual(self.sales_count(), before)

    def test_e02_bad_quantities(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        before = self.sales_count()
        for q in (0, -1, 100_001):
            self.assertEqual(self.sell(m, q).status_code, 422, q)
        self.assertEqual(self.sales_count(), before)
        self.assertEqual(self.stock(m), 10)

    def test_e03_quantity_above_stock(self):
        m = self.make_med([(3, self.FUTURE, "active")])
        for q in (4, 100_000):
            r = self.sell(m, q)
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["code"], "stock_insufficient")
        self.assertEqual(self.stock(m), 3)

    def test_e04_e05_e06_expiry_boundary(self):
        today = clock.today()
        for exp, ok in ((today - timedelta(days=1), False), (today, False), (today + timedelta(days=1), True)):
            m = self.make_med([(5, exp, "active")])
            r = self.sell(m, 1)
            self.assertEqual(r.status_code == 200, ok, (exp, r.text))
            self.assertEqual(self.stock(m), 4 if ok else 5)

    def test_e07_quarantined_and_empty_batches(self):
        m = self.make_med([(5, self.FUTURE, "quarantined"), (0, self.FUTURE, "active")])
        r = self.sell(m, 1)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.stock(m), 5)

    def test_e08_unknown_and_inactive_medicine(self):
        self.assertEqual(self.sell(99999999).status_code, 404)
        m = self.make_med([(5, self.FUTURE, "active")])
        db = SessionLocal()
        try:
            db.get(Medicine, m).is_active = False
            db.commit()
        finally:
            db.close()
        r = self.sell(m)
        self.assertEqual(r.status_code, 404, r.text)

    def test_e09_duplicate_line(self):
        m = self.make_med([(5, self.FUTURE, "active")])
        r = self.sell(m, items=[{"medicine_id": m, "quantity": 1}, {"medicine_id": m, "quantity": 1}])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "sale_duplicate_line")
        self.assertEqual(self.stock(m), 5)

    def test_e10_unknown_unit_is_not_a_server_error(self):
        m = self.make_med([(5, self.FUTURE, "active")])
        for unit in ("pallet", "", "BOX "):
            r = self.sell(m, items=[{"medicine_id": m, "quantity": 1, "unit": unit}])
            self.assertLess(r.status_code, 500, (unit, r.text))
        self.assertLessEqual(self.stock(m), 5)

    def test_e11_second_line_out_of_stock_keeps_first_line_stock(self):
        a = self.make_med([(5, self.FUTURE, "active")])
        b = self.make_med([(1, self.FUTURE, "active")])
        before = self.sales_count()
        r = self.sell(a, items=[{"medicine_id": a, "quantity": 2}, {"medicine_id": b, "quantity": 2}])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual((self.stock(a), self.stock(b)), (5, 1))
        self.assertEqual(self.sales_count(), before)

    def test_e12_race_for_the_last_box(self):
        m = self.make_med([(1, self.FUTURE, "active")])
        results = []

        def go():
            results.append(self.sell(m, 1).status_code)

        threads = [threading.Thread(target=go) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results).count(200), 1, results)
        self.assertTrue(all(code in (200, 400, 409) for code in results), results)
        self.assertEqual(self.stock(m), 0)

    def test_e13_e14_idempotency(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        before = self.sales_count()
        r1 = self.sell(m, 2, idempotency_key="edge-key-1")
        r2 = self.sell(m, 2, idempotency_key="edge-key-1")
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertEqual(r1.json()["invoice_number"], r2.json()["invoice_number"])
        self.assertEqual(self.sales_count(), before + 1)
        self.assertEqual(self.stock(m), 8)
        r3 = self.sell(m, 3, idempotency_key="edge-key-1")
        self.assertEqual(r3.status_code, 422, r3.text)
        self.assertEqual(r3.json()["code"], "idempotency_key_reused")
        self.assertEqual(self.stock(m), 8)

    def test_e15_oversized_text_is_refused_cleanly(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        before = self.sales_count()
        r = self.sell(m, 1, notes="x" * 256)
        self.assertEqual(r.status_code, 422, r.text)
        # name, phone and address are cut to their column width, never a server error
        cut = self.sell(m, 1, customer_name="n" * 300, customer_phone="1" * 90, customer_address="a" * 400)
        self.assertEqual(cut.status_code, 200, cut.text)
        self.assertEqual(self.stock(m), 9)
        m = self.make_med([(10, self.FUTURE, "active")])
        before = self.sales_count()
        self.assertEqual(self.sales_count(), before)
        self.assertEqual(self.stock(m), 10)
        # the limits themselves are fine
        ok = self.sell(m, 1, notes="x" * 255, customer_name="n" * 140)
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_e16_free_line_is_allowed(self):
        m = self.make_med([(5, self.FUTURE, "active")])
        r = self.sell(m, 1, items=[{"medicine_id": m, "quantity": 1, "discount_amount": 10.0}], amount_paid=0)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total_amount"], 0)

    def test_e17_payment_below_total(self):
        m = self.make_med([(5, self.FUTURE, "active")])
        r = self.sell(m, 1, amount_paid=9.99)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "payment_insufficient")
        self.assertEqual(self.stock(m), 5)

    def test_e18_return_limits(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        s = self.sell(m, 3).json()
        item = s["items"][0]["id"]
        url = f"/api/sales/{s['id']}/returns"
        self.assertEqual(self.c.post(url, headers=self.h, json={"items": [{"sale_item_id": item, "quantity": 4}]}).status_code, 400)
        self.assertEqual(self.c.post(url, headers=self.h, json={"items": [{"sale_item_id": item, "quantity": 0}]}).status_code, 422)
        self.assertEqual(self.c.post(url, headers=self.h, json={"items": []}).status_code, 422)
        self.assertEqual(self.c.post(url, headers=self.h, json={"items": [{"sale_item_id": 99999999, "quantity": 1}]}).status_code, 400)
        self.assertEqual(self.c.post(f"/api/sales/99999999/returns", headers=self.h, json={"items": [{"sale_item_id": item, "quantity": 1}]}).status_code, 404)
        self.assertEqual(self.c.post(url, headers=self.h, json={"items": [{"sale_item_id": item, "quantity": 2}]}).status_code, 200)
        r = self.c.post(url, headers=self.h, json={"items": [{"sale_item_id": item, "quantity": 2}]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.stock(m), 9)
        # the last box closes the invoice, and its refunds add up to what was paid
        self.assertEqual(self.c.post(url, headers=self.h, json={"items": [{"sale_item_id": item, "quantity": 1}]}).status_code, 200)
        self.assertEqual(self.stock(m), 10)
        listed = self.c.get(f"/api/returns?sale_id={s['id']}", headers=self.h).json()
        self.assertAlmostEqual(sum(x["refund_amount"] for x in listed), s["total_amount"], places=2)

    def test_e19_e20_refund_twice_and_return_after_refund(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        s = self.sell(m, 2).json()
        self.assertEqual(self.stock(m), 8)
        self.assertEqual(self.c.post(f"/api/sales/{s['id']}/refund", headers=self.h).status_code, 200)
        self.assertEqual(self.stock(m), 10)
        again = self.c.post(f"/api/sales/{s['id']}/refund", headers=self.h)
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual(self.stock(m), 10)
        r = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": s["items"][0]["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.stock(m), 10)
        self.assertEqual(self.c.post("/api/sales/99999999/refund", headers=self.h).status_code, 404)

    def test_e21_blank_idempotency_key_is_no_key(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        a = self.sell(m, 1, idempotency_key="   ")
        b = self.sell(m, 1, idempotency_key="   ")
        self.assertEqual((a.status_code, b.status_code), (200, 200))
        self.assertNotEqual(a.json()["invoice_number"], b.json()["invoice_number"])

    def test_e22_e23_e24_return_invoice_new_batch_input(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        self.assertEqual(self.sell(m, 5).status_code, 200)
        line = {"medicine_id": m, "quantity": 1, "unit_price": 10.0}
        post = lambda **kw: self.c.post("/api/returns", headers=self.h, json={"branch_id": 1, "items": [{**line, **kw}]})
        # batch number wider than its column: refused cleanly (PostgreSQL would answer 500)
        r = post(batch_number="B" * 81, expiry_date=str(self.FUTURE))
        self.assertEqual(r.status_code, 422, r.text)
        # a blank batch number must not open a nameless batch: the box goes back to the existing batch
        r = post(batch_number="   ", expiry_date=str(self.FUTURE))
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(MedicineBatch).filter(MedicineBatch.medicine_id == m).count(), 1)
        finally:
            db.close()
        # a box that expired since the sale still comes back, and the lot it lands in stays expired (#2054):
        # refusing the return pushed the box onto a live lot, where it sold as new stock
        r = post(batch_number="NEW-1", expiry_date=str(clock.today()))
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            lot = (db.query(MedicineBatch)
                   .filter(MedicineBatch.medicine_id == m, MedicineBatch.batch_number == "NEW-1").one())
            self.assertEqual("expired", lot.status, "the returned expired lot must not be reactivated")
            self.assertEqual(1, lot.quantity)
        finally:
            db.close()
        self.assertEqual(self.stock(m), 7, "the box is physically back on the shelf")

    def test_a_return_with_no_batch_is_refused_rather_than_landing_on_the_latest_lot(self):
        # two live lots with different expiries; a return that names no batch used to land on the LATEST one (#2045)
        m = self.make_med([(10, self.FUTURE, "active")])
        db = SessionLocal()
        try:
            db.add(MedicineBatch(medicine_id=m, branch_id=1, batch_number="LATE", quantity=10,
                                 purchase_price=5, selling_price=10,
                                 expiry_date=self.FUTURE + timedelta(days=200), status="active"))
            db.commit()
            late = (db.query(MedicineBatch)
                    .filter(MedicineBatch.medicine_id == m, MedicineBatch.batch_number == "LATE").one())
            late_id, late_qty = late.id, late.quantity
        finally:
            db.close()
        self.assertEqual(self.sell(m, 1).status_code, 200)
        r = self.c.post("/api/returns", headers=self.h,
                        json={"branch_id": 1, "items": [{"medicine_id": m, "quantity": 1}]})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "return_batch_required")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(MedicineBatch).filter(MedicineBatch.id == late_id).one().quantity, late_qty,
                             "nothing may land on a lot the box never left")
        finally:
            db.close()

    def test_e25_pooled_unit_stock_boundary(self):
        m = self.make_med([(2, self.FUTURE, "active")], strips_per_box=2, tablets_per_strip=5)  # 20 tablets
        r = self.sell(m, items=[{"medicine_id": m, "quantity": 1, "unit": "box"}, {"medicine_id": m, "quantity": 11, "unit": "tablet"}])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "stock_insufficient")
        self.assertEqual(self.stock(m), 2)
        r = self.sell(m, items=[{"medicine_id": m, "quantity": 1, "unit": "box"}, {"medicine_id": m, "quantity": 2, "unit": "strip"}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.sell(m, 1).status_code, 400)  # nothing left, not even a loose tablet

    def test_e26_return_invoice_without_any_sale(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        r = self.c.post("/api/returns", headers=self.h, json={"branch_id": 1, "items": [{"medicine_id": m, "quantity": 1}]})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self.stock(m), 10)

    _phone = 0

    def make_customer(self, points=0):
        type(self)._phone += 1
        db = SessionLocal()
        try:
            cust = Customer(name_en="Edge Cust", name_ar="عميل", phone="0100000%04d" % type(self)._phone, loyalty_points=points)
            db.add(cust)
            db.commit()
            return cust.id
        finally:
            db.close()

    def customer(self, cid):
        db = SessionLocal()
        try:
            c = db.get(Customer, cid)
            return c.loyalty_points, c.debt_balance
        finally:
            db.close()

    def test_e27_cashier_discount_cap_boundary(self):
        m = self.make_med([(20, self.FUTURE, "active")])
        self.assertEqual(self.sell(m, 1, headers=self.hc, discount_amount=1.0).status_code, 200)  # exactly 10% of 10.00
        r = self.sell(m, 1, headers=self.hc, discount_amount=1.01)
        self.assertEqual(r.status_code, 403, r.text)
        r = self.sell(m, 1, headers=self.hc, discount_amount=0.5, items=[{"medicine_id": m, "quantity": 1, "discount_amount": 0.6}])
        self.assertEqual(r.status_code, 403, r.text)  # line and invoice discounts count together
        self.assertEqual(self.stock(m), 19)

    def test_e28_discount_above_invoice_value(self):
        m = self.make_med([(20, self.FUTURE, "active")])
        for over in ({"discount_amount": 10.01}, {"items": [{"medicine_id": m, "quantity": 1, "discount_amount": 10.01}]}):
            r = self.sell(m, 1, **over)
            self.assertEqual(r.status_code, 400, (over, r.text))
        self.assertEqual(self.stock(m), 20)

    def test_e29_loyalty_points_limits(self):
        m = self.make_med([(20, self.FUTURE, "active")])
        cid = self.make_customer(points=10)
        r = self.sell(m, 1, customer_id=cid, redeem_loyalty_points=11)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.customer(cid)[0], 10)
        cid2 = self.make_customer(points=20)  # 20 points = 10 EGP = the whole invoice
        r = self.sell(m, 1, customer_id=cid2, redeem_loyalty_points=20, amount_paid=0)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total_amount"], 0)
        self.assertEqual(self.customer(cid2)[0], 0)
        cid3 = self.make_customer(points=50)  # 21 points are worth more than the invoice
        r = self.sell(m, 1, customer_id=cid3, redeem_loyalty_points=21, amount_paid=0)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.customer(cid3)[0], 50)

    def test_e30_credit_sale_then_refund_clears_the_debt(self):
        m = self.make_med([(20, self.FUTURE, "active")])
        cid = self.make_customer()
        s = self.sell(m, 3, customer_id=cid, payment_method="credit", amount_paid=10.0).json()  # 30 due, 10 paid
        self.assertEqual(self.customer(cid)[1], 20)
        r = self.c.post(f"/api/sales/{s['id']}/refund", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.customer(cid)[1], 0)
        self.assertEqual(self.stock(m), 20)

    def test_e31_split_payment_edges(self):
        m = self.make_med([(20, self.FUTURE, "active")])
        for legs in ([{"method": "cash", "amount": 4}, {"method": "card", "amount": 5.99}],  # 0.01 short
                     [{"method": "credit", "amount": 10}], [{"method": "cash", "amount": 0}],
                     [{"method": "cash", "amount": -1}, {"method": "card", "amount": 11}]):
            r = self.sell(m, 1, payments=legs)
            self.assertIn(r.status_code, (400, 422), (legs, r.text))
        self.assertEqual(self.stock(m), 20)
        r = self.sell(m, 1, payments=[{"method": "cash", "amount": 4}, {"method": "card", "amount": 6}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["change_amount"], 0)

    def _race(self, n, fn):
        out = []
        ts = [threading.Thread(target=lambda: out.append(fn())) for _ in range(n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        return out

    def test_e32_concurrent_refunds_of_one_sale(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        s = self.sell(m, 4).json()
        codes = self._race(5, lambda: self.c.post(f"/api/sales/{s['id']}/refund", headers=self.h).status_code)
        self.assertEqual(codes.count(200), 1, codes)
        self.assertEqual(self.stock(m), 10)

    def test_e33_concurrent_returns_never_exceed_the_sold_quantity(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        s = self.sell(m, 3).json()
        item = s["items"][0]["id"]
        codes = self._race(4, lambda: self.c.post(f"/api/sales/{s['id']}/returns", headers=self.h, json={"items": [{"sale_item_id": item, "quantity": 2}]}).status_code)
        self.assertEqual(codes.count(200), 1, codes)
        self.assertEqual(self.stock(m), 9)

    def test_e34_concurrent_duplicate_submit_with_one_key(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        before = self.sales_count()
        codes = self._race(5, lambda: self.sell(m, 1, idempotency_key="edge-race-key").status_code)
        self.assertEqual(codes, [200] * 5, codes)
        self.assertEqual(self.sales_count(), before + 1)
        self.assertEqual(self.stock(m), 9)

    def test_e35_tax_rate_extremes(self):
        m = self.make_med([(10, self.FUTURE, "active")])
        self.assertEqual(self.sell(m, 1, tax_rate=101).status_code, 422)
        self.assertEqual(self.sell(m, 1, tax_rate=-1).status_code, 422)
        r = self.sell(m, 1, tax_rate=100)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total_amount"], 20)


if __name__ == "__main__":
    unittest.main()
