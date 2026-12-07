"""Randomized return/refund edge sweep, full stack through the API.

Each scenario sells a random mix (box/strip/tablet lines, cash or credit, sometimes a part payment),
then plays a random script of partial returns, over-return attempts (must be refused), idempotent
replays (must not double-apply), debt payments and shift close/reopen (return after "period close").
After every accepted return it checks the invariants from the database; at full return it checks
money, points, debt and stock conservation exactly.
"""
import copy
import os
import random
import threading
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retfuzz_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fuzz.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Sale, SaleItem, SaleReturn, SaleReturnItem  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

D = Decimal


class ReturnFuzz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers ---------------------------------------------------------------

    def db(self):
        return SessionLocal()

    def make_stock(self):
        """One plain-box medicine and one strip medicine with known stock, isolated per scenario."""
        type(self).n += 1
        db = self.db()
        try:
            box = Medicine(name_en=f"FuzzBox{self.n}", name_ar="ع", barcode=f"FB-{self.n}", purchase_price=10.0,
                           selling_price=25.0, min_stock=0, strips_per_box=1, tablets_per_strip=1)
            strip = Medicine(name_en=f"FuzzStrip{self.n}", name_ar="ش", barcode=f"FS-{self.n}", purchase_price=20.0,
                             selling_price=40.0, min_stock=0, strips_per_box=2, tablets_per_strip=5)
            db.add(box)
            db.add(strip)
            db.flush()
            db.add(MedicineBatch(medicine_id=box.id, branch_id=1, batch_number=f"B{self.n}", quantity=60,
                                 purchase_price=10.0, expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.add(MedicineBatch(medicine_id=strip.id, branch_id=1, batch_number=f"S{self.n}", quantity=30,
                                 purchase_price=20.0, expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            return box.id, strip.id
        finally:
            db.close()

    def make_customer(self, points=100):
        db = self.db()
        try:
            c = Customer(name_en="Fuzz", name_ar="ف", phone=f"017{random.randint(10000000, 99999999)}", loyalty_points=points)
            db.add(c)
            db.commit()
            return c.id, points
        finally:
            db.close()

    def stock_tablets(self, med_id):
        """Everything sellable for the medicine, in tablets."""
        db = self.db()
        try:
            med = db.query(Medicine).get(med_id)
            tpb = max(1, (med.strips_per_box or 1) * (med.tablets_per_strip or 1))
            total = 0
            for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med_id, MedicineBatch.status == "active").all():
                total += (b.quantity or 0) * tpb + (b.loose_units or 0)
            return total
        finally:
            db.close()

    def customer_row(self, cid):
        db = self.db()
        try:
            c = db.query(Customer).get(cid)
            return D(c.debt_balance or 0), int(c.loyalty_points or 0)
        finally:
            db.close()

    def open_shift_now(self):
        r = self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()
        if r.get("shift"):
            return r["shift"]["id"]
        self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["id"]

    def close_shift_now(self):
        cur = self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()
        sid = cur["shift"]["id"]
        expected = cur["shift"]["figures"]["expected_cash"]
        # a refund-heavy fuzz drawer can go negative with a zero float; count zero and explain the gap
        counted = max(0, expected)
        r = self.c.post(f"/api/shifts/{sid}/close", headers=self.h, json={"counted_cash": counted, "difference_reason": "fuzz close"})
        self.assertEqual(r.status_code, 200, r.text)

    # -- the fuzz --------------------------------------------------------------

    def run_scenario(self, seed):
        rng = random.Random(seed)
        box_med, strip_med = self.make_stock()
        cid, points0 = self.make_customer()
        start_stock = {box_med: self.stock_tablets(box_med), strip_med: self.stock_tablets(strip_med)}

        # a random sale: 1-3 lines across both medicines and units
        lines = []
        for _ in range(rng.randint(1, 3)):
            med = rng.choice([box_med, strip_med])
            if med == box_med:
                unit, qty = "box", rng.randint(1, 3)
            else:
                unit, qty = rng.choice([("box", rng.randint(1, 2)), ("strip", rng.randint(1, 3)), ("tablet", rng.randint(1, 9))])
            lines.append({"medicine_id": med, "quantity": qty, "unit": unit})
        credit = rng.random() < 0.5
        body = {"branch_id": 1, "customer_id": cid, "items": lines, "payment_method": "credit" if credit else "cash"}
        paid_now = 0 if credit else 100000  # a credit sale starts unpaid, or the debt script has nothing to play with
        r = self.c.post("/api/sales", headers=self.h, json={**body, "amount_paid": paid_now})
        if r.status_code != 200:  # stock overlap between lines of the same med can refuse; reroll simpler
            lines = [lines[0]]
            r = self.c.post("/api/sales", headers=self.h, json={**body, "items": lines, "amount_paid": paid_now})
            self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        if credit:
            # a random part payment now, more may come during the script
            total = D(sale["total_amount"])
            down = (total * D(rng.choice([0, 25, 50, 80])) / D(100)).quantize(D("0.01"))
            if down > 0:
                r = self.c.post(f"/api/customers/{cid}/payments", headers=self.h,
                                json={"amount": float(down), "method": "cash", "branch_id": 1})
                self.assertEqual(r.status_code, 200, r.text)
        items = {it["id"]: it for it in sale["items"]}
        paid_total = D(sale["total_amount"])
        earned = int(sale.get("loyalty_points_earned") or 0)

        refunds_ok = []          # (return id, key, the body that wrote it): a replay sends that body back verbatim
        cash_out = D(0)          # sum of (refund - debt_part): money actually handed back
        keys = 0

        def state():
            db = self.db()
            try:
                rets = db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).all()
                rit = db.query(SaleReturnItem).join(SaleReturn, SaleReturnItem.return_id == SaleReturn.id).filter(SaleReturn.sale_id == sale["id"]).all()
                return rets, rit
            finally:
                db.close()

        def check_invariants():
            rets, rit = state()
            # per line: never more returned than sold
            for iid, it in items.items():
                back = sum(x.quantity for x in rit if x.sale_item_id == iid)
                self.assertLessEqual(back, it["quantity"], f"line {iid} over-returned")
            # money: never more refunded than the invoice total
            refunded = sum((D(x.refund_amount) for x in rets), D(0))
            self.assertLessEqual(refunded, paid_total + D("0.001"))
            # customer never negative
            debt, points = self.customer_row(cid)
            self.assertGreaterEqual(debt, 0)
            self.assertGreaterEqual(points, 0)
            # batches never negative, loose units stay normalized
            db = self.db()
            try:
                for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id.in_([box_med, strip_med])).all():
                    self.assertGreaterEqual(b.quantity or 0, 0)
                    self.assertGreaterEqual(b.loose_units or 0, 0)
            finally:
                db.close()

        # random script of ~14 operations
        for _ in range(14):
            op = rng.random()
            if op < 0.55:
                # a return attempt: sometimes over the remaining quantity (must refuse)
                iid = rng.choice(list(items))
                over = rng.random() < 0.3
                qty = rng.randint(1, items[iid]["quantity"] + (3 if over else 0))
                keys += 1
                key = f"fuzz-{seed}-{keys}"
                body = {"items": [{"sale_item_id": iid, "quantity": qty}], "reason": "fuzz"}
                r = self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": key},
                                json=body)
                if r.status_code == 200:
                    refunds_ok.append((r.json()["id"], key, body))
                    cash_out += D(r.json()["refund_amount"]) - D(r.json()["debt_part"] or 0)
                    check_invariants()
                else:
                    self.assertEqual(r.status_code, 400, r.text)
                    self.assertIn(r.json()["code"], ("return_quantity_exceeds", "sale_not_completed"), r.text)
            elif op < 0.7 and refunds_ok:
                # replay an accepted key with the very body that wrote it: the same return comes back, nothing
                # double-applies, and the answer says it is a replay. A key names one request, so another body under
                # the same key is another request and is refused with 422 - the rule this file has to respect.
                rid, key, body = rng.choice(refunds_ok)
                before, _ = state()
                r = self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": key},
                                json=copy.deepcopy(body))
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["id"], rid)
                self.assertEqual("true", r.headers.get("Idempotent-Replayed"),
                                 "a replay has to say it is a replay, not only answer with the same document")
                after, _ = state()
                self.assertEqual(len(before), len(after), "a replay created a second return")
            elif op < 0.85 and credit:
                # a debt payment against the credit sale
                r = self.c.post(f"/api/customers/{cid}/payments", headers=self.h,
                                json={"amount": rng.choice([5, 20, 50]), "method": "cash", "branch_id": 1})
                self.assertIn(r.status_code, (200, 400))  # 400 when nothing left to pay
            else:
                # period close: close the drawer, open a new one; returns must key to the NEW shift
                self.close_shift_now()
                new_shift = self.open_shift_now()
                iid = rng.choice(list(items))
                keys += 1
                key = f"fuzz-{seed}-{keys}"
                body = {"items": [{"sale_item_id": iid, "quantity": 1}], "reason": "after close"}
                r = self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": key},
                                json=body)
                if r.status_code == 200:
                    refunds_ok.append((r.json()["id"], key, body))
                    cash_out += D(r.json()["refund_amount"]) - D(r.json()["debt_part"] or 0)
                    db = self.db()
                    try:
                        ret = db.query(SaleReturn).get(r.json()["id"])
                        self.assertEqual(ret.shift_id, new_shift, "the refund must key to the refund day's drawer")
                    finally:
                        db.close()
                    check_invariants()
                else:
                    self.assertIn(r.json()["code"], ("return_quantity_exceeds", "sale_not_completed"), r.text)

        # return everything still out there; then the conservation laws must hold exactly
        for iid, it in items.items():
            db = self.db()
            try:
                left = it["quantity"] - sum(
                    x.quantity for x in db.query(SaleReturnItem).join(SaleReturn, SaleReturnItem.return_id == SaleReturn.id)
                    .filter(SaleReturn.sale_id == sale["id"], SaleReturnItem.sale_item_id == iid).all())
            finally:
                db.close()
            if left > 0:
                keys += 1
                r = self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": f"fuzz-{seed}-{keys}"},
                                json={"items": [{"sale_item_id": iid, "quantity": left}], "reason": "final"})
                self.assertEqual(r.status_code, 200, r.text)
                cash_out += D(r.json()["refund_amount"]) - D(r.json()["debt_part"] or 0)

        rets, _ = state()
        refunded = sum((D(x.refund_amount) for x in rets), D(0))
        # money: everything the customer paid comes back
        self.assertEqual(refunded, paid_total, "full return must refund the paid total exactly")
        # the invoice counts as refunded
        db = self.db()
        try:
            self.assertEqual(db.query(Sale).get(sale["id"]).status, "refunded")
        finally:
            db.close()
        # debt: a credit sale's remaining debt is fully cancelled; the customer's balance returns to zero
        debt, points = self.customer_row(cid)
        self.assertEqual(debt, D(0), "a fully returned credit sale leaves no debt")
        # cash conservation: handed back at the till == what the customer had actually paid
        payments = D(0) if not credit else self._payments_total(cid)
        expected_cash_back = paid_total if not credit else payments
        self.assertEqual(cash_out, expected_cash_back, "cash back == what the customer paid; the rest cancelled debt")
        # points: earned clawed back, balance restored, never negative
        self.assertEqual(points, points0, f"points restored (earned {earned} on the sale)")
        # stock: everything is back on the shelf, tablets included
        for med, start in start_stock.items():
            self.assertEqual(self.stock_tablets(med), start, f"medicine {med} stock restored")

    def _payments_total(self, cid):
        db = self.db()
        try:
            from app.models import CustomerPayment
            return sum((D(p.amount) for p in db.query(CustomerPayment).filter(CustomerPayment.customer_id == cid).all()), D(0))
        finally:
            db.close()

    def test_scenario_seed_7(self):
        self.run_scenario(7)

    def test_scenario_seed_99(self):
        self.run_scenario(99)

    def test_scenario_seed_12345(self):
        self.run_scenario(12345)

    def test_scenario_seed_2026(self):
        self.run_scenario(2026)

    def test_concurrent_returns_on_one_line_different_keys_cannot_double_apply(self):
        """Two cashiers return the same line at the same moment with different idempotency keys: one wins,
        the other must see return_quantity_exceeds, and the stock/money lands exactly once."""
        box_med, _strip_med = self.make_stock()
        cid, _points0 = self.make_customer()
        start = self.stock_tablets(box_med)
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": cid, "payment_method": "cash",
                                                            "items": [{"medicine_id": box_med, "quantity": 1, "unit": "box"}], "amount_paid": 100000})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        iid = sale["items"][0]["id"]
        results = []

        def go(tag):
            results.append(self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": f"race-{tag}"},
                                       json={"items": [{"sale_item_id": iid, "quantity": 1}], "reason": "race"}).status_code)

        ts = [threading.Thread(target=go, args=(t,)) for t in ("a", "b")]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(sorted(results), [200, 400], f"exactly one return may land: {results}")
        db = self.db()
        try:
            rets = db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).all()
            self.assertEqual(len(rets), 1)
            self.assertEqual(D(rets[0].refund_amount), D(sale["total_amount"]))
            self.assertEqual(db.query(Sale).get(sale["id"]).status, "refunded")
        finally:
            db.close()
        self.assertEqual(self.stock_tablets(box_med), start, "the box came back exactly once")


if __name__ == "__main__":
    unittest.main()
