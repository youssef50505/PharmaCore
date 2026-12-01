"""Randomized sales-flow reconciliation: after a random walk of cash/credit/insurance sales with
discounts and point redemptions, debt payments, partial returns and full refunds, every surface the
money touched must tie to the operation log: customer debt and loyalty balances, sellable stock,
the analytics day total, the insurance company's claim balance, and the shift's expected cash at
close (counted == expected, zero difference). Same style as test_stock_reconciliation_randomized.
Deterministic seed. Isolated temporary SQLite database.

Model notes: amounts that depend on checkout math (tax, discount caps) are taken from the API
responses; the points clawback share uses the app's own _points_share (unit-tested elsewhere) so
this file tests that the surfaces AGREE, not the rounding itself. Returns/refunds are only made on
plain cash sales in v1 (credit and insurance refund splits are covered by their own suites)."""
import os
import random
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salesrecon_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'salesrecon.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.returns_service import _points_share  # noqa: E402
from app.shared.services import D  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()
OPENING = Decimal("500")


class SalesReconciliationRandomized(unittest.TestCase):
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
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": float(OPENING)})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.rng = random.Random(20261202)
        self.deltas = Decimal("0")  # my cash in/out inside the shift, on top of the baseline expected cash
        self.debt = {}       # customer_id -> Decimal
        self.points = {}     # customer_id -> int
        self.boxes = {}      # medicine_id -> int
        self.gross = Decimal("0")
        self.refunds = Decimal("0")
        self.claims = Decimal("0")
        self.sales = []      # completed, returnable/refundable plain cash sales (response dicts)
        self.returned = {}   # sale_id -> Decimal refunded so far
        self.meds = []

    def mk_world(self):
        db = SessionLocal()
        try:
            for i, price in enumerate((25, 40, 60)):
                m = Medicine(name_en=f"Recon Sale {i}", name_ar=f"دواء بيع {i}", barcode=f"SREC{i}",
                             purchase_price=10, selling_price=price, min_stock=0, strips_per_box=2, tablets_per_strip=5)
                db.add(m)
                db.flush()
                db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"SR-{i}", quantity=40,
                                     purchase_price=10, expiry_date=clock.today() + timedelta(days=400)))
                self.meds.append(m.id)
                self.boxes[m.id] = 40
            db.commit()
        finally:
            db.close()

    def mk_customer(self, name):
        r = self.c.post("/api/customers", headers=self.h, json={"name_en": name, "phone": f"0130000{self.rng.randrange(10000):04d}", "address": "1 Recon St"})
        self.assertEqual(r.status_code, 200, r.text)
        cid = r.json()["id"]
        self.debt[cid] = Decimal("0")
        self.points[cid] = 0
        return cid

    def mk_insured(self, cust):
        co = self.c.post("/api/insurance/companies", headers=self.h, json={"name_en": "Recon Co", "default_coverage_pct": 0})
        self.assertEqual(co.status_code, 200, co.text)
        pol = self.c.post(f"/api/customers/{cust}/policies", headers=self.h,
                          json={"company_id": co.json()["id"], "member_no": "MR1", "coverage_pct": 80})
        self.assertEqual(pol.status_code, 200, pol.text)
        return co.json()["id"], pol.json()["id"]

    def checkout(self, cust, method, qty, med, discount=0, redeem=0, policy=None, paid=100000):
        body = {"branch_id": 1, "payment_method": method, "amount_paid": paid,
                "items": [{"medicine_id": med, "quantity": qty}]}
        if cust:
            body["customer_id"] = cust
        if discount:
            body["discount_amount"] = discount
        if redeem:
            body["redeem_loyalty_points"] = redeem
        if policy:
            body["insurance_policy_id"] = policy
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_random_walk_ties_out(self):
        # baselines: the seed made its own sales today, so every surface is compared as a delta
        t0 = clock.today()
        an0 = D(self.c.get(f"/api/reports/analytics?date_from={t0}&date_to={t0}", headers=self.h).json()["summary"]["total_sales"])
        db = SessionLocal()
        try:
            from app.models import Shift
            from app.modules.pos.shift_read_model import shift_figures
            shift = db.query(Shift).filter(Shift.status == "open", Shift.branch_id == 1).order_by(Shift.id.desc()).first()
            self.shift_id = shift.id
            base_expected = D(shift_figures(db, shift)["expected_cash"])
        finally:
            db.close()
        self.mk_world()
        cust_a = self.mk_customer("Recon A")   # cash + points
        cust_b = self.mk_customer("Recon B")   # credit
        cust_c = self.mk_customer("Recon C")   # insurance
        co_id, pol_id = self.mk_insured(cust_c)

        for step in range(48):
            op = self.rng.choice(["cash", "cash", "cash", "credit", "pay", "return", "refund", "insured"])
            med = self.rng.choice(self.meds)
            if op == "cash":
                cust = self.rng.choice([None, cust_a, cust_a])
                redeem = 0
                if cust and self.points[cust] > 4 and self.rng.random() < 0.4:
                    redeem = self.rng.randrange(1, min(20, self.points[cust]))
                s = self.checkout(cust, "cash", self.rng.randrange(1, 3), med,
                                  discount=self.rng.choice([0, 0, 2, 5]), redeem=redeem)
                total = D(s["total_amount"])
                self.deltas += total
                self.gross += total
                self.boxes[med] -= s["items"][0]["quantity"]
                if cust:
                    self.points[cust] += int(s["loyalty_points_earned"]) - int(s["loyalty_points_redeemed"])
                if cust is None or cust == cust_a:
                    self.sales.append(s)
            elif op == "credit":
                s = self.checkout(cust_b, "credit", 1, med, paid=self.rng.choice([0, 10, 30]))
                total, down = D(s["total_amount"]), min(D(s["amount_paid"]), D(s["total_amount"]))
                self.debt[cust_b] += total - down
                self.deltas += down
                self.gross += total
                self.boxes[med] -= 1
                self.points[cust_b] += int(s["loyalty_points_earned"])
            elif op == "pay":
                if self.debt[cust_b] <= 0:
                    continue
                amount = min(self.debt[cust_b], Decimal(self.rng.randrange(5, 60)))
                r = self.c.post(f"/api/customers/{cust_b}/payments", headers=self.h,
                                json={"amount": float(amount), "method": "cash", "branch_id": 1})
                self.assertEqual(r.status_code, 200, r.text)
                self.debt[cust_b] -= amount
                self.deltas += amount
                self.points[cust_b] += int(amount // Decimal("20"))
            elif op == "return":
                pool = [s for s in self.sales if s["status"] == "completed" and s["id"] not in self.returned]
                if not pool:
                    continue
                s = self.rng.choice(pool)
                item = s["items"][0]
                r = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.h,
                                json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
                self.assertEqual(r.status_code, 200, r.text)
                ret = r.json()
                refunded = D(ret["refund_amount"])
                before = self.returned.get(s["id"], Decimal("0"))
                self.returned[s["id"]] = before + refunded
                total = D(s["total_amount"])
                self.deltas -= refunded - D(ret["debt_part"] or 0)
                self.refunds += refunded
                self.boxes[med_of(s)] += 1 if item["quantity"] >= 1 else 0
                if s.get("customer_id"):
                    lost = _points_share(s["loyalty_points_earned"], before, before + refunded, total)
                    back = _points_share(s["loyalty_points_redeemed"], before, before + refunded, total)
                    cid = s["customer_id"]
                    self.points[cid] = max(0, self.points[cid] - lost + back)
                if item["quantity"] == 1:
                    pass  # fully returned: stays out of the refund pool via the status flip
                self.sales = [x if x["id"] != s["id"] else {**x, "status": "completed"} for x in self.sales]
            elif op == "refund":
                pool = [s for s in self.sales if s["status"] == "completed" and s["id"] not in self.returned]
                if not pool:
                    continue
                s = self.rng.choice(pool)
                r = self.c.post(f"/api/sales/{s['id']}/refund", headers=self.h)
                self.assertEqual(r.status_code, 200, r.text)
                total = D(s["total_amount"])
                self.deltas -= total
                self.refunds += total
                self.boxes[med_of(s)] += s["items"][0]["quantity"]
                if s.get("customer_id"):
                    cid = s["customer_id"]
                    self.points[cid] = max(0, self.points[cid] - int(s["loyalty_points_earned"]) + int(s["loyalty_points_redeemed"]))
                self.sales = [x if x["id"] != s["id"] else {**x, "status": "refunded"} for x in self.sales]
            else:  # insured
                s = self.checkout(cust_c, "cash", 1, med, policy=pol_id)
                ins = s["insurance"]
                self.deltas += D(ins["customer_share"])
                self.claims += D(ins["company_share"])
                self.gross += D(s["total_amount"])
                self.boxes[med] -= 1
                self.points[cust_c] += int(s["loyalty_points_earned"])

        # 1. customer balances and 2. stock tie (read straight from the database)
        from app.models import Customer
        db = SessionLocal()
        try:
            for cid in (cust_a, cust_b, cust_c):
                c = db.get(Customer, cid)
                self.assertAlmostEqual(float(c.debt_balance or 0), float(self.debt[cid]), places=2, msg=f"debt cust {cid}")
                self.assertEqual(int(c.loyalty_points or 0), self.points[cid], f"points cust {cid}")
            for med in self.meds:
                qty = sum(b.quantity for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med).all())
                self.assertEqual(qty, self.boxes[med], f"stock med {med}")
        finally:
            db.close()
        # 3. analytics day total ties (gross minus refunds on the refund day: everything happened today)
        t = clock.today()
        an = self.c.get(f"/api/reports/analytics?date_from={t}&date_to={t}", headers=self.h).json()
        self.assertAlmostEqual(float(D(an["summary"]["total_sales"]) - an0), float(self.gross - self.refunds), places=2)
        # 4. insurance claim balance ties
        st = self.c.get(f"/api/insurance/companies/{co_id}/statement", headers=self.h).json()
        self.assertAlmostEqual(float(st["totals"]["outstanding"]), float(self.claims), places=2)
        # 5. the shift closes clean: expected moved by exactly my cash deltas, counted matches, zero difference
        counted = base_expected + self.deltas
        r = self.c.post(f"/api/shifts/{self.shift_id}/close", headers=self.h, json={"counted_cash": float(counted), "reason": "recon"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        exp = body.get("expected_cash", body.get("shift", {}).get("expected_cash"))
        self.assertAlmostEqual(float(exp), float(counted), places=2)
        diff = body.get("difference", body.get("shift", {}).get("difference"))
        self.assertAlmostEqual(float(diff), 0.0, places=2)


def med_of(sale):
    return sale["items"][0]["medicine_id"]


if __name__ == "__main__":
    unittest.main()
