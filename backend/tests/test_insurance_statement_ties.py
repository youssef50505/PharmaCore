"""A company statement is money on a page: its totals have to be the sum of the lines under them.

The statement is printed for an insurance company and read against their own ledger, so a header figure that does
not equal the lines it heads is a wrong bill - the same defect the day sheet and the purchase order carried. The
guard: every total equals the sum of its line field, the settled figure equals the settlements the statement itself
lists, and it holds for a multi-claim statement, after a partial settlement, in both the undated and the dated read.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_ties_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins_ties.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

D = Decimal


class InsuranceStatementTieTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                                   Medicine.controlled_class == "").first().id
            db.query(MedicineBatch).filter(MedicineBatch.medicine_id == cls.med_id).update({MedicineBatch.quantity: 100000})
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def insured_sale(self, co, n):
        cu = self.c.post("/api/customers", headers=self.h,
                         json={"name_en": f"Tie Cust {n}", "phone": f"0170000{n:04d}", "address": "5 Corniche"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cu}/policies", headers=self.h, json={"company_id": co}).json()["id"]
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000,
            "insurance_policy_id": pol, "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        return sale.json()

    def company_with_claims(self, count=3):
        type(self).n += 1
        co = self.c.post("/api/insurance/companies", headers=self.h,
                         json={"name_en": f"Tie Co {self.n}", "default_coverage_pct": 80}).json()["id"]
        for i in range(count):
            self.insured_sale(co, self.n * 10 + i)
        return co

    def statement(self, co, **params):
        r = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h, params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def assert_ties(self, body, where):
        totals, lines = body["totals"], body["lines"]
        self.assertEqual(D(str(totals["claimed"])), sum((D(str(l["company_share"])) for l in lines), D("0")), where)
        self.assertEqual(D(str(totals["reversed"])), sum((D(str(l["reversed"])) for l in lines), D("0")), where)
        self.assertEqual(D(str(totals["outstanding"])), sum((D(str(l["outstanding"])) for l in lines), D("0")), where)
        self.assertEqual(D(str(totals["settled"])), sum((D(str(l["settled"])) for l in lines), D("0")), where)
        allocated = sum((D(str(a["amount"])) for s in body["settlements"] for a in s["allocations"]), D("0"))
        self.assertEqual(D(str(totals["settled"])), allocated, f"{where}: settled is not what the settlements list shows")
        # the balance is a running one: what was owed before the period, plus what moved inside it. Without `opening`
        # the equation only closes on a window that starts at the first claim, which is why #1847 printed a balance the
        # screen could not reconcile with its own cards.
        self.assertEqual(D(str(totals["closing"])),
                         D(str(totals["opening"])) + D(str(totals["claimed"])) - D(str(totals["reversed"]))
                         - D(str(totals["settled"])), where)
        self.assertEqual(D(str(totals["outstanding"])), D(str(totals["closing"])),
                         f"{where}: the card and the balance are the same figure")

    def test_the_undated_statement_ties_after_a_partial_settlement(self):
        co = self.company_with_claims(3)
        owed = D(str(self.statement(co)["totals"]["outstanding"]))
        self.assertGreater(owed, D("0"))
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.h,
                        json={"amount": float(owed / 2), "method": "bank"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assert_ties(self.statement(co), "undated")

    def test_a_dated_statement_ties_inside_its_own_window(self):
        co = self.company_with_claims(3)
        today = clock.today()
        self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.h, json={"amount": 5, "method": "bank"})
        self.assert_ties(self.statement(co, **{"from": (today - timedelta(days=7)).isoformat(), "to": today.isoformat()}),
                         "dated")
        self.assert_ties(self.statement(co, **{"from": today.isoformat(), "to": today.isoformat()}), "today only")

    def test_a_statement_of_one_claim_ties_too(self):
        co = self.company_with_claims(1)
        self.assert_ties(self.statement(co), "single claim")


if __name__ == "__main__":
    unittest.main()
