"""A return entered without the invoice, on an insured sale, splits the way the sale did (#1979).

Measured before the fix on `edb7b0ad`: sale 2 x 100.00 with the insurer at 80% (company 160.00, customer 40.00), one
unit back through `POST /api/returns` paid the customer 100.00 - five times their share - left the claim at
`reversed 0.00 / outstanding 160.00`, and took the drawer to -60.00. The same unit through the invoice-linked route
paid 20.00 and took 80.00 off the claim.

The cause is one assumption: the standalone route priced the refund from the catalogue price and the invoice total,
never from the sale line the goods came from, so it never knew the customer had only paid a fifth of that line and
never reversed the insurer's part. The ledger was already ready for the split (`_sale_entries` books `company_part`
as the 1110 leg and `refund_amount - company_part` as the cash leg), so what was missing was the split itself.

Each case sells its own medicine, so the line the return reads is the line its own test created.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_standalone_ins_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class InsuredStandaloneReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        assert cls.c.post("/api/shifts/open", headers=cls.admin,
                          json={"branch_id": 1, "opening_cash": 500}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def med(self):
        """A medicine created for this case alone: a return can then only read a line this test created, never the
        demo seed's history for the same product."""
        type(self).n += 1
        n = self.n
        db = SessionLocal()
        try:
            med = Medicine(name_en=f"Testmed {n}", name_ar=f"دوا تجريبي {n}", barcode=f"TEST{n:06d}",
                           selling_price=100, purchase_price=60, strips_per_box=1, tablets_per_strip=1,
                           requires_prescription=False, controlled_class="")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"B{n:04d}",
                                 expiry_date=today() + timedelta(days=400), quantity=100, loose_units=0,
                                 initial_quantity=100, purchase_price=60, status="active"))
            db.commit()
            return med.id
        finally:
            db.close()

    def insured_policy(self, pct=80):
        n = self.n
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": f"Co{n}", "default_coverage_pct": 0})
        self.assertEqual(co.status_code, 200, co.text)
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": f"Cust{n}", "phone": f"0120002{n:04d}", "address": "12 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        pol = self.c.post(f"/api/customers/{cu.json()['id']}/policies", headers=self.admin,
                          json={"company_id": co.json()["id"], "member_no": f"M{n}", "coverage_pct": pct})
        self.assertEqual(pol.status_code, 200, pol.text)
        return co.json()["id"], cu.json()["id"], pol.json()["id"]

    def insured_sale(self, med_id=None, qty=2):
        med_id = med_id or self.med()
        co, cust, pol = self.insured_policy()
        sale = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cust, "payment_method": "cash", "amount_paid": 100000,
            "insurance_policy_id": pol, "items": [{"medicine_id": med_id, "quantity": qty}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        return co, sale.json()

    def cash_sale(self, med_id=None, qty=2):
        med_id = med_id or self.med()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": f"Walk{self.n}", "phone": f"0120003{self.n:04d}",
                               "address": "12 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        sale = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu.json()["id"], "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": med_id, "quantity": qty}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        self.assertIsNone(sale.json().get("insurance"))
        return sale.json()

    def claim_totals(self, company_id):
        r = self.c.get(f"/api/insurance/companies/{company_id}/statement", headers=self.admin,
                       params={"date_from": str(today()), "date_to": str(today())})
        self.assertEqual(r.status_code, 200, r.text)
        return {k: Decimal(str(v)) for k, v in r.json()["totals"].items()}

    def balances(self):
        r = self.c.get("/api/ledger/trial-balance", headers=self.admin,
                       params={"date_from": str(today()), "date_to": str(today()), "branch_id": 1})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        rows = body if isinstance(body, list) else (body.get("rows") or body.get("lines") or body.get("accounts") or [])
        out = {}
        for row in rows:
            code = str(row.get("account") or row.get("code") or "")
            if code:
                out[code] = Decimal(str(row.get("balance") or 0))
        return out

    def return_without_invoice(self, med_id, qty=1, batch_id=None):
        item = {"medicine_id": med_id, "quantity": qty}
        if batch_id:
            item["batch_id"] = batch_id
        return self.c.post("/api/returns", headers=self.admin, json={
            "branch_id": 1, "refund_method": "cash", "items": [item], "reason": "returned"})

    def return_on_invoice(self, sale, qty=1):
        item = sale["items"][0]
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin,
                           json={"items": [{"sale_item_id": item["id"], "quantity": qty}],
                                 "reason": "returned"})

    def test_a_standalone_return_pays_the_customer_their_share_and_reverses_the_claim(self):
        """The customer paid a fifth of that unit: they get a fifth of it back, and the company stops owing the rest."""
        med_id = self.med()
        company, sale = self.insured_sale(med_id)
        total = Decimal(str(sale["total_amount"]))
        claim = sale["insurance"]
        company_share = Decimal(str(claim["company_share"]))
        customer_share = Decimal(str(claim["customer_share"]))
        self.assertGreater(company_share, 0)

        before = self.balances()
        r = self.return_without_invoice(med_id)
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()

        gross = Decimal(str(ret["refund_amount"]))
        insured = Decimal(str(ret["company_part"] or 0))
        # one of the two units the invoice charged: half the invoice, and half of each share of it
        self.assertEqual(gross, total / 2, "the return gives back one of the two units the invoice charged")
        self.assertEqual(insured, company_share / 2, "the insurer's share of that unit comes off the claim")
        self.assertEqual(gross - insured, customer_share / 2, "and that is the cash the customer is owed")

        totals = self.claim_totals(company)
        self.assertEqual(totals["reversed"], company_share / 2, totals)
        self.assertEqual(totals["outstanding"], company_share / 2, totals)

        after = self.balances()
        self.assertEqual(after["1000"] - before["1000"], -(customer_share / 2),
                         "the drawer pays the customer's share only")
        self.assertEqual(after["1110"] - before["1110"], -(company_share / 2), "the receivable drops with the claim")

    def test_the_two_routes_hand_back_the_same_money(self):
        """Same goods, same day: the route the cashier used must not change what the customer or the company pays."""
        med_a = self.med()
        company_a, sale_a = self.insured_sale(med_a)
        r_invoice = self.return_on_invoice(sale_a)
        self.assertEqual(r_invoice.status_code, 200, r_invoice.text)
        inv = r_invoice.json()
        invoice_net = Decimal(str(inv["refund_amount"])) - Decimal(str(inv["company_part"] or 0))
        invoice_reversed = self.claim_totals(company_a)["reversed"]

        med_b = self.med()
        company_b, _sale_b = self.insured_sale(med_b)
        r_standalone = self.return_without_invoice(med_b)
        self.assertEqual(r_standalone.status_code, 200, r_standalone.text)
        alone = r_standalone.json()
        alone_net = Decimal(str(alone["refund_amount"])) - Decimal(str(alone["company_part"] or 0))
        alone_reversed = self.claim_totals(company_b)["reversed"]

        self.assertEqual(alone_net, invoice_net, "the customer is handed the same money on both routes")
        self.assertEqual(alone_reversed, invoice_reversed, "and the company is owed the same on both routes")
        self.assertGreater(alone_reversed, 0)

    def test_an_uninsured_standalone_return_still_pays_the_full_price(self):
        """Nothing insured means nothing to reverse: the customer paid the whole line, so they get the whole share."""
        med_id = self.med()
        sale = self.cash_sale(med_id)
        total = Decimal(str(sale["total_amount"]))

        r = self.return_without_invoice(med_id)
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        self.assertEqual(Decimal(str(ret["company_part"] or 0)), Decimal("0.00"))
        self.assertEqual(Decimal(str(ret["refund_amount"])), total / 2)

    def test_an_insured_item_with_no_line_to_read_asks_for_the_invoice(self):
        """The allowance cannot know the split, so it does not guess: it asks for the paper that does (#1979)."""
        med_id = self.med()
        self.insured_sale(med_id)
        # the only line is already fully returned, so there is nothing left to read the split from
        r_first = self.return_without_invoice(med_id, qty=2)
        self.assertEqual(r_first.status_code, 200, r_first.text)
        r_second = self.return_without_invoice(med_id, qty=1)
        self.assertEqual(r_second.status_code, 409, r_second.text)
        detail = r_second.json()["detail"]
        self.assertIn("return_insured_needs_invoice", str(r_second.json()))
        self.assertIn("الفاتورة", detail)


if __name__ == "__main__":
    unittest.main()
