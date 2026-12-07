"""Money has to add up to the piaster: discounts and tax rounding, partial returns across rails,
the drawer against the shift figures, and two tills selling the last unit at the same time.

These are reconciliation checks, not feature tests: every assertion compares one money figure
the pharmacy acts on against another figure computed from the same sale, so a lost or doubled
piaster anywhere in the chain fails here.
"""
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_recon_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'recon.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def q2(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def login(c, u, p):
    return {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}


class MoneyReconciliationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            rows = (
                db.query(Medicine, MedicineBatch)
                .join(MedicineBatch, MedicineBatch.medicine_id == Medicine.id)
                .filter(
                    Medicine.requires_prescription == False,  # noqa: E712
                    # this file reconciles money, not VAT: its baskets are exempt medicines, so the figures it
                    # checks are the figures the shop charges. The one test that measures VAT makes its own items.
                    Medicine.tax_treatment == "exempt",
                    Medicine.controlled_class == "",
                    MedicineBatch.branch_id == 1,
                    MedicineBatch.status == "active",
                    MedicineBatch.quantity >= 10,
                )
                .order_by(Medicine.selling_price.desc())
                .all()
            )
            seen, cls.meds, cls.batches = set(), [], {}
            for med, batch in rows:
                if med.id in seen:
                    continue
                seen.add(med.id)
                cls.meds.append((med.id, float(med.selling_price), int(batch.quantity)))
                cls.batches[med.id] = batch.id
            assert len(cls.meds) >= 3, cls.meds
            # three taxable lines for the one test that is about VAT rounding, at prices that keep the maths readable
            cls.taxables = []
            for i, price in enumerate((100.0, 50.0, 20.0)):
                item = Medicine(name_en=f"TAXABLE-RECON-{i}", name_ar="صنف خاضع", barcode=f"RECON-TAX-{i}",
                                purchase_price=price / 2, selling_price=price, min_stock=0, category="Cosmetics",
                                tax_treatment="shop", tax_reason_code="shop_default")
                db.add(item)
                db.flush()
                db.add(MedicineBatch(medicine_id=item.id, branch_id=1, batch_number=f"RECON-TB-{i}", quantity=100,
                                     loose_units=0, initial_quantity=100, purchase_price=price / 2,
                                     expiry_date=__import__("app.core.clock", fromlist=["clock"]).today()
                                     + __import__("datetime").timedelta(days=300), status="active"))
                cls.taxables.append((item.id, price, 100))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.cashier = login(cls.c, "cashier", "cash123")
        r = cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100})
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # ---- helpers -------------------------------------------------------------------------
    def sale(self, items, expect=200, headers=None, **kw):
        body = {"branch_id": 1, "items": [{"medicine_id": mid, "quantity": q} for mid, q in items], **kw}
        r = self.c.post("/api/sales", headers=headers or self.cashier, json=body)
        self.assertEqual(r.status_code, expect, r.text)
        return r.json()

    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.admin,
                        json={"name_en": f"Recon{self.n}", "phone": f"0150000{self.n:04d}", "address": "9 Corniche"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def drawer(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        rows = body["shifts"] if isinstance(body, dict) and "shifts" in body else body
        row = next(x for x in rows if x["id"] == self.shift_id)
        return row

    def return_items(self, sale, pairs):
        type(self).n += 1
        r = self.c.post(
            f"/api/sales/{sale['id']}/returns",
            headers={**self.cashier, "Idempotency-Key": f"recon-{sale['id']}-{self.n}"},
            json={"items": [{"sale_item_id": it, "quantity": q} for it, q in pairs]},
        )
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # ---- 1. discount + tax rounding to the piaster ---------------------------------------
    def _shop_rate(self, value):
        session = SessionLocal()
        try:
            session.merge(SystemSetting(key="tax_rate", value=value))
            session.commit()
        finally:
            session.close()

    def test_discount_and_tax_rounding_lands_on_the_piaster(self):
        # medicines are exempt, so the VAT test sells the taxable lines it made for itself
        (m1, p1, _), (m2, p2, _), (m3, p3, _) = self.taxables[0], self.taxables[1], self.taxables[2]
        items = [(m1, 1), (m2, 2), (m3, 3)]
        # Deliberate: the seed marks medicines exempt (VAT Art. 22). This is the taxed bill this file is about,
        # so its three lines are marked taxable here on purpose instead of inheriting the seed's exemption.
        def _taxable(meds, treatment):
            session = SessionLocal()
            try:
                for mid in meds:
                    session.query(Medicine).filter(Medicine.id == mid).update({"tax_treatment": treatment})
                session.commit()
            finally:
                session.close()
        _taxable((m1, m2, m3), "shop")
        # #2281: a stated rate has to be the shop's rate, so this 7% bill says the shop charges 7% while it runs
        self._shop_rate("7")
        self.addCleanup(self._shop_rate, "14")
        self.addCleanup(_taxable, (m1, m2, m3), "exempt")  # the rest of the file keeps the seed's exemption
        gross = q2(Decimal(str(p1)) + Decimal(str(p2)) * 2 + Decimal(str(p3)) * 3)
        disc = Decimal("5.55")
        taxable = gross - disc
        tax = q2(taxable * Decimal("7") / Decimal("100"))
        total = q2(taxable + tax)
        s = self.sale(items, headers=self.admin, discount_amount=float(disc), tax_rate=7, payment_method="cash", amount_paid=float(total))
        self.assertEqual(q2(s["total_amount"]), total, f"total {s['total_amount']} vs {total}")
        self.assertEqual(q2(s["tax_amount"]), tax)
        self.assertEqual(q2(s["discount_amount"]), disc)
        # the lines still add up to the gross, and the tenders cover the total exactly
        self.assertEqual(q2(sum(Decimal(str(i["line_total"])) for i in s["items"])), gross)
        self.assertEqual(q2(sum(Decimal(str(p["amount"])) for p in s["payments"])), total)
        self.assertEqual(q2(s["change_amount"]), Decimal("0.00"))

    # ---- 2. partial returns across rails add back up to the sale --------------------------
    def test_partial_returns_across_rails_add_back_to_the_sale(self):
        mid, price, _ = self.meds[0]
        total = q2(Decimal(str(price)) * 2)
        cash_leg = q2(total / 2)
        card_leg = q2(total - cash_leg)
        s = self.sale([(mid, 2)], payment_method="cash", amount_paid=float(total),
                      payments=[{"method": "cash", "amount": float(cash_leg)}, {"method": "card", "amount": float(card_leg)}])
        self.assertEqual(q2(s["total_amount"]), total)
        item_id = s["items"][0]["id"]
        r1 = self.return_items(s, [(item_id, 1)])
        r2 = self.return_items(s, [(item_id, 1)])
        refunds = q2(Decimal(str(r1["refund_amount"])) + Decimal(str(r2["refund_amount"])))
        self.assertEqual(refunds, total, f"refunds {refunds} vs sale {total}")
        cash_back = q2(sum(Decimal(str((r.get("rails") or {}).get("cash", 0))) for r in (r1, r2)))
        card_back = q2(sum(Decimal(str((r.get("rails") or {}).get("card", 0))) for r in (r1, r2)))
        self.assertEqual(cash_back, cash_leg, f"cash back {cash_back} vs cash leg {cash_leg}")
        self.assertEqual(card_back, card_leg, f"card back {card_back} vs card leg {card_leg}")

    def test_three_returns_of_one_unit_never_lose_a_piaster(self):
        mid, price, _ = self.meds[1]
        total = q2(Decimal(str(price)) * 3)
        s = self.sale([(mid, 3)], payment_method="cash", amount_paid=float(total))
        item_id = s["items"][0]["id"]
        got = [q2(self.return_items(s, [(item_id, 1)])["refund_amount"]) for _ in range(3)]
        self.assertEqual(q2(sum(got)), total, f"refunds {got} vs sale {total}")

    # ---- 3. the drawer agrees with the shift figures ------------------------------------
    def expected_cash(self) -> Decimal:
        return q2(Decimal(str(self.drawer()["expected_cash"])))

    def test_drawer_matches_the_shift_figures(self):
        mid, price, _ = self.meds[2]
        e0 = self.expected_cash()
        s_cash = self.sale([(mid, 1)], payment_method="cash", amount_paid=price)
        e1 = self.expected_cash()
        self.assertEqual(q2(e1 - e0), q2(s_cash["total_amount"]), "a cash sale must land in the drawer to the piaster")
        # a credit sale takes nothing at the till, so the drawer must not move at all
        cust = self.customer()
        s_credit = self.sale([(mid, 1)], customer_id=cust, payment_method="credit", amount_paid=0)
        self.assertEqual(self.expected_cash(), e1, "a credit sale must not move drawer cash")
        self.assertAlmostEqual(float(s_credit["amount_paid"]), 0.0)
        # collecting 20 of that debt in cash does move it
        pay = self.c.post(f"/api/customers/{cust}/payments", headers=self.cashier,
                          json={"amount": 20, "method": "cash", "branch_id": 1})
        self.assertEqual(pay.status_code, 200, pay.text)
        e2 = self.expected_cash()
        self.assertEqual(q2(e2 - e1), Decimal("20.00"), "a cash debt collection must land in the drawer")
        # and refunding the cash sale takes exactly its refund back out
        item_id = s_cash["items"][0]["id"]
        ret = self.return_items(s_cash, [(item_id, 1)])
        e3 = self.expected_cash()
        self.assertEqual(q2(e2 - e3), q2(ret["refund_amount"]), "a cash refund must leave the drawer by its own amount")
        self.assertEqual(q2(ret["refund_amount"]), q2(s_cash["total_amount"]), "returning the only unit refunds the invoice")

    # ---- 4. two tills selling the last unit at the same time ----------------------------
    def test_two_tills_cannot_sell_the_same_last_unit(self):
        mid, price, available = self.meds[3] if len(self.meds) > 3 else self.meds[0]
        db = SessionLocal()
        try:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == self.batches[mid]).first()
            batch.quantity = 1
            batch.initial_quantity = 1
            db.commit()
        finally:
            db.close()
        def sell():
            return TestClient(app).post("/api/sales", headers=self.cashier,
                                         json={"branch_id": 1, "items": [{"medicine_id": mid, "quantity": 1}],
                                               "payment_method": "cash", "amount_paid": price})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: sell(), range(2)))
        codes = sorted(r.status_code for r in results)
        # one till wins; the other is refused by the stock guard (400 stock_insufficient today, 409 stock_conflict
        # when the batch lock loses the race). What matters is that exactly one sale exists and stock never dips.
        self.assertEqual(codes[0], 200, [r.text for r in results])
        self.assertIn(codes[1], (400, 409), [r.text for r in results])
        db = SessionLocal()
        try:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == self.batches[mid]).first()
            self.assertGreaterEqual(int(batch.quantity), 0, "stock went negative")
        finally:
            db.close()


    # ---- 5. a price change between scan and checkout is not charged silently ------------
    def medicine_row(self, mid):
        r = self.c.get("/api/medicines?limit=200", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()
        rows = rows if isinstance(rows, list) else rows.get("items", [])
        return next(x for x in rows if x["id"] == mid)

    def live_price(self, mid):
        return float(self.medicine_row(mid)["selling_price"])

    def set_price(self, mid, value):
        row = self.medicine_row(mid)
        headers = {**self.admin}
        if row.get("etag"):
            headers["If-Match"] = row["etag"]
        r = self.c.put(f"/api/medicines/{mid}", headers=headers, json={"selling_price": value})
        self.assertEqual(r.status_code, 200, r.text)

    def test_price_change_between_scan_and_checkout_is_refused(self):
        """The till quoted one price; the catalogue changed before F9. Charging the new price silently is a
        wrong bill the customer never agreed to, so the sale has to be refused and the line re-read."""
        mid, price, _ = self.meds[0]
        new_price = round(price + 14, 2)
        self.set_price(mid, new_price)
        r = self.c.post("/api/sales", headers=self.cashier, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": new_price,
            "items": [{"medicine_id": mid, "quantity": 1, "unit_price": price}],
        })
        self.assertEqual(r.status_code, 409, "charged a price the cashier never showed: " + r.text[:240])
        self.assertEqual(r.json().get("code"), "price_changed")
        self.set_price(mid, price)  # put the catalogue back for the tests that follow

    # ---- 6. the books' cash account and the drawer move together ------------------------
    def cash_account(self):
        from app.core.clock import today
        t = today()
        r = self.c.get("/api/ledger/trial-balance", headers=self.admin,
                       params={"date_from": t.replace(day=1).isoformat(), "date_to": t.isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        acc = next(a for a in r.json()["accounts"] if a["code"] == "1000")
        return q2(Decimal(str(acc["balance"])))

    def test_books_cash_account_moves_with_the_drawer(self):
        mid, price, _ = self.meds[2]
        books0, drawer0 = self.cash_account(), self.expected_cash()
        s = self.sale([(mid, 1)], payment_method="cash", amount_paid=price)
        books1, drawer1 = self.cash_account(), self.expected_cash()
        self.assertEqual(q2(books1 - books0), q2(s["total_amount"]), "the cash sale must reach the books")
        self.assertEqual(q2(drawer1 - drawer0), q2(books1 - books0), "drawer and cash account must move by the same money")


    # ---- 7. an insured sale splits the bill and a return never refunds the insurer ------
    def test_insured_sale_splits_the_bill_and_the_return_excludes_the_insurer(self):
        mid = self.meds[0][0]
        price = self.live_price(mid)
        cust = self.customer()
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "Recon Insurer", "default_coverage_pct": 60})
        self.assertEqual(co.status_code, 200, co.text)
        pol = self.c.post(f"/api/customers/{cust}/policies", headers=self.admin,
                          json={"company_id": co.json()["id"], "coverage_pct": 60})
        self.assertEqual(pol.status_code, 200, pol.text)
        s = self.sale([(mid, 1)], customer_id=cust, insurance_policy_id=pol.json()["id"],
                      payment_method="cash", amount_paid=price)
        total = q2(s["total_amount"])
        legs = {p["method"]: q2(p["amount"]) for p in s["payments"]}
        self.assertEqual(q2(legs.get("insurance", 0)), q2(total * Decimal("0.60")), "the insurer owes its share")
        self.assertEqual(q2(sum(legs.values()) - q2(s["change_amount"])), total, "the tenders less change must equal the bill")
        ret = self.return_items(s, [(s["items"][0]["id"], 1)])
        refund = q2(ret["refund_amount"])
        company = q2(ret.get("company_part") or 0)
        rails = ret.get("rails") or {}
        self.assertEqual(refund, total, "returning the only unit returns the whole invoice value")
        self.assertEqual(company, q2(total * Decimal("0.60")), "the insurer's share of the return is claimed back from the insurer")
        self.assertEqual(q2(sum(Decimal(str(v)) for v in rails.values())), q2(refund - company),
                         "the cash the customer gets back is his own share, never the insurer's")
        self.assertNotIn("insurance", rails, "an insurance share is never a refund rail")

    # ---- 8. a drawer shortfall reaches the books ---------------------------------------
    def test_drawer_shortfall_reaches_the_books(self):
        mid = self.meds[1][0]
        price = self.live_price(mid)
        self.sale([(mid, 1)], payment_method="cash", amount_paid=price)
        expected = self.expected_cash()
        books_before = self.cash_account()
        counted = q2(expected - Decimal("5.00"))
        closed = self.c.post(f"/api/shifts/{self.shift_id}/close", headers=self.admin,
                             json={"counted_cash": float(counted), "notes": "recon short",
                                   "difference_reason": "drawer short 5",
                                   "close_reason": "the owner counted the till"})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(q2(closed.json()["difference"]), Decimal("-5.00"))
        self.assertEqual(q2(self.cash_account() - books_before), Decimal("-5.00"),
                         "a short drawer must come out of the books' cash, or the books hold money that is not there")
        reopened = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 100})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        type(self).shift_id = reopened.json()["id"]

    # ---- 9. money cannot be paid out twice by racing requests --------------------------
    def test_two_debt_payments_cannot_overpay_the_debt(self):
        mid = self.meds[0][0]
        price = self.live_price(mid)
        cust = self.customer()
        self.sale([(mid, 1)], customer_id=cust, payment_method="credit", amount_paid=0)
        def pay():
            return TestClient(app).post(f"/api/customers/{cust}/payments", headers=self.admin,
                                        json={"amount": price, "method": "cash", "branch_id": 1})
        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(lambda _: pay(), range(2)))
        codes = sorted(r.status_code for r in res)
        self.assertEqual(codes, [200, 400], [r.text for r in res])
        rows = self.c.get("/api/customers?limit=200", headers=self.admin).json()
        row = next(x for x in rows if x["id"] == cust)
        self.assertEqual(q2(row["debt_balance"]), Decimal("0.00"), "debt must land on zero, never below")

    def test_two_returns_of_the_only_unit_pay_out_once(self):
        mid = self.meds[0][0]
        price = self.live_price(mid)
        s = self.sale([(mid, 1)], payment_method="cash", amount_paid=price)
        item = s["items"][0]["id"]
        drawer0 = self.expected_cash()
        def ret(key):
            return TestClient(app).post(f"/api/sales/{s['id']}/returns", headers={**self.admin, "Idempotency-Key": key},
                                        json={"items": [{"sale_item_id": item, "quantity": 1}]})
        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(ret, ["recon-race-a", "recon-race-b"]))
        self.assertEqual(sorted(r.status_code for r in res), [200, 400], [r.text for r in res])
        self.assertEqual(q2(drawer0 - self.expected_cash()), q2(s["total_amount"]), "the drawer pays the refund once")

    def test_the_same_return_key_replays_instead_of_paying_twice(self):
        mid = self.meds[0][0]
        price = self.live_price(mid)
        s = self.sale([(mid, 1)], payment_method="cash", amount_paid=price)
        item = s["items"][0]["id"]
        body = {"items": [{"sale_item_id": item, "quantity": 1}]}
        a = self.c.post(f"/api/sales/{s['id']}/returns", headers={**self.admin, "Idempotency-Key": "recon-same-key"}, json=body)
        b = self.c.post(f"/api/sales/{s['id']}/returns", headers={**self.admin, "Idempotency-Key": "recon-same-key"}, json=body)
        self.assertEqual((a.status_code, b.status_code), (200, 200))
        self.assertEqual(q2(a.json()["refund_amount"]), q2(b.json()["refund_amount"]))
        from app.models import SaleReturn
        db = SessionLocal()
        try:
            rows = db.query(SaleReturn).filter(SaleReturn.sale_id == s["id"]).all()
            self.assertEqual(len(rows), 1, "a replayed key must not write a second return")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
