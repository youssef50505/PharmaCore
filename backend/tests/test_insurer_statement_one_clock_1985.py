"""The insurer statement runs on one clock: opening + claims - returns - settlements = closing, on the closing date (#1985).

Before this the statement had no opening balance, and `claimed`, `reversed` and `settled` were measured inside the
range while `outstanding` was the claim's status today. A January statement read 0.00 owed while the ledger carried the
unpaid claims of the months before it, and a December statement showed a settlement against a claim that was not on the
page.

Three claims of one size `s` on 15 September, 15 October and 15 November, and one settlement of half a claim banked on
20 November (allocated to the oldest claim first). The figures below are worked by hand from `s` and `h = s / 2`.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, time, date
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_clock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'clock.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ClaimSettlement, Medicine, MedicineBatch, Sale, SaleClaim, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

D = Decimal


def noon(y, m, d):
    return datetime.combine(date(y, m, d), time(12, 0))


class InsurerStatementOneClock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                                   Medicine.controlled_class == "").first().id
            db.query(MedicineBatch).filter(MedicineBatch.medicine_id == cls.med_id).update({MedicineBatch.quantity: 100000})
            db.commit()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        co = cls.c.post("/api/insurance/companies", headers=cls.h, json={"name_en": "OneClock Co", "default_coverage_pct": 80}).json()["id"]
        cls.co = co
        sales = []
        for i in range(3):
            cu = cls.c.post("/api/customers", headers=cls.h,
                            json={"name_en": f"Clock Cust {i}", "phone": f"0180000{i:04d}", "address": "5 Corniche"}).json()["id"]
            pol = cls.c.post(f"/api/customers/{cu}/policies", headers=cls.h, json={"company_id": co}).json()["id"]
            r = cls.c.post("/api/sales", headers=cls.h, json={
                "branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000,
                "insurance_policy_id": pol, "items": [{"medicine_id": cls.med_id, "quantity": 2}]})
            assert r.status_code == 200, r.text
            sales.append(r.json())
        cls.s = D(str(sales[0]["insurance"]["company_share"]))
        assert cls.s > 0 and all(D(str(x["insurance"]["company_share"])) == cls.s for x in sales)
        cls.h_ = (cls.s / 2).quantize(D("0.01"))
        r = cls.c.post(f"/api/insurance/companies/{co}/settlements", headers=cls.h, json={"amount": float(cls.h_), "method": "bank"})
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        with SessionLocal() as db:
            for sale, day in zip(sales, (noon(2026, 9, 15), noon(2026, 10, 15), noon(2026, 11, 15))):
                db.query(Sale).filter(Sale.id == sale["id"]).update({Sale.created_at: day})
                db.query(SaleClaim).filter(SaleClaim.sale_id == sale["id"]).update({SaleClaim.created_at: day})
            db.get(ClaimSettlement, sid).created_at = noon(2026, 11, 20)
            db.commit()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def stmt(self, **params):
        r = self.c.get(f"/api/insurance/companies/{self.co}/statement", headers=self.h, params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def totals(self, body):
        return {k: D(str(v)) for k, v in body["totals"].items()}

    def test_october_opens_with_september_and_closes_with_both(self):
        t = self.totals(self.stmt(**{"from": "2026-10-01", "to": "2026-10-31"}))
        s = self.s
        self.assertEqual(t, {"opening": s, "claimed": s, "reversed": D("0"), "settled": D("0"),
                             "closing": 2 * s, "outstanding": 2 * s})

    def test_november_carries_two_claims_in_and_shows_the_settlement_against_the_oldest(self):
        body = self.stmt(**{"from": "2026-11-01", "to": "2026-11-30"})
        t, s, h = self.totals(body), self.s, self.h_
        self.assertEqual(t, {"opening": 2 * s, "claimed": s, "reversed": D("0"), "settled": h,
                             "closing": 3 * s - h, "outstanding": 3 * s - h})
        # the one claim on the page is November's own, still wholly open at the end of the month: the 100.00-style
        # settlement went to the September claim, which is not on this page and is in the opening instead
        self.assertEqual([D(str(l["outstanding"])) for l in body["lines"]], [s])
        self.assertEqual([D(str(l["settled"])) for l in body["lines"]], [D("0")])

    def test_a_month_with_no_claims_still_owes_what_it_carried(self):
        """December has no claim and no settlement: the company still owes what the three claims left, not 0.00."""
        t = self.totals(self.stmt(**{"from": "2026-12-01", "to": "2026-12-31"}))
        s, h = self.s, self.h_
        self.assertEqual(t["opening"], 3 * s - h)
        self.assertEqual((t["claimed"], t["reversed"], t["settled"]), (D("0"), D("0"), D("0")))
        self.assertEqual(t["closing"], 3 * s - h)

    def test_the_whole_book_agrees_with_the_last_month_and_with_the_ledger(self):
        whole = self.totals(self.stmt())
        s, h = self.s, self.h_
        self.assertEqual(whole, {"opening": D("0"), "claimed": 3 * s, "reversed": D("0"), "settled": h,
                                 "closing": 3 * s - h, "outstanding": 3 * s - h})
        december = self.totals(self.stmt(**{"from": "2026-12-01", "to": "2026-12-31"}))
        self.assertEqual(december["closing"], whole["closing"])
        led = self.c.get("/api/ledger/reconciliation", headers=self.h, params={"as_of": clock.today().isoformat()}).json()
        self.assertTrue(led["insurance"]["matches"], led["insurance"])

    def test_every_month_closes_where_the_next_one_opens(self):
        months = [("2026-09-01", "2026-09-30"), ("2026-10-01", "2026-10-31"), ("2026-11-01", "2026-11-30"),
                  ("2026-12-01", "2026-12-31")]
        previous = None
        for lo, hi in months:
            t = self.totals(self.stmt(**{"from": lo, "to": hi}))
            self.assertEqual(t["closing"], t["opening"] + t["claimed"] - t["reversed"] - t["settled"], lo)
            if previous is not None:
                self.assertEqual(t["opening"], previous["closing"], lo)
            previous = t

    def test_a_return_leaves_the_claim_on_the_day_of_the_return(self):
        """A claim made in September and returned in full on 20 October is owed in September's closing and not in
        October's: the insurer's part of a return moves on the return's own date, not on the claim's."""
        co = self.c.post("/api/insurance/companies", headers=self.h, json={"name_en": "Returned Co", "default_coverage_pct": 80}).json()["id"]
        cu = self.c.post("/api/customers", headers=self.h,
                         json={"name_en": "Returned Cust", "phone": "01810009999", "address": "6 Corniche"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cu}/policies", headers=self.h, json={"company_id": co}).json()["id"]
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000,
            "insurance_policy_id": pol, "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        sale = sale.json()
        share = D(str(sale["insurance"]["company_share"]))
        item = sale["items"][0]
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": item["id"], "quantity": item["quantity"]}],
                                "refund_method": "cash"})
        self.assertEqual(ret.status_code, 200, ret.text)
        with SessionLocal() as db:
            db.query(Sale).filter(Sale.id == sale["id"]).update({Sale.created_at: noon(2026, 9, 15)})
            db.query(SaleClaim).filter(SaleClaim.sale_id == sale["id"]).update({SaleClaim.created_at: noon(2026, 9, 15)})
            db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).update({SaleReturn.created_at: noon(2026, 10, 20)})
            db.commit()

        def at(lo, hi):
            r = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h, params={"from": lo, "to": hi})
            self.assertEqual(r.status_code, 200, r.text)
            return {k: D(str(v)) for k, v in r.json()["totals"].items()}
        z = D("0")
        self.assertEqual(at("2026-09-01", "2026-09-30"), {"opening": z, "claimed": share, "reversed": z, "settled": z,
                                                          "closing": share, "outstanding": share})
        self.assertEqual(at("2026-10-01", "2026-10-31"), {"opening": share, "claimed": z, "reversed": share, "settled": z,
                                                          "closing": z, "outstanding": z})
        self.assertEqual(at("2026-11-01", "2026-11-30")["opening"], z)


if __name__ == "__main__":
    unittest.main()
