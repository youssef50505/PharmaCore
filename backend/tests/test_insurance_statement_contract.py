"""GET /api/insurance/companies/{id}/statement - the read contract of a company statement.

Cases TC-INS-STMT-01..07. A reversed range is a client mistake and answers 400 date_range_invalid instead of a
200 that looks like "this company owes nothing"; a single day, a window with no claims, and an unbounded read all
stay valid; the line and total shapes stay complete; and the endpoint keeps its owner-only gate.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_stmt_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins_stmt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LINE_FIELDS = {"claim_id", "sale_id", "invoice_number", "date", "customer", "member_no", "invoice_total",
               "coverage_pct", "company_share", "reversed", "settled", "outstanding", "credit"}
# `opening` and `closing` carry the balance the period moved (see #1847); `outstanding` is the same figure as
# `closing` under the name the screen's card has always read
TOTAL_FIELDS = {"opening", "claimed", "reversed", "settled", "closing", "outstanding"}


class InsuranceStatementContractTests(unittest.TestCase):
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
        cls.h = {}
        for user, pw in (("admin", "admin123"), ("delivery", "deliver123")):
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pw})
            cls.h[user] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def insured_company(self):
        """A company with one insured invoice dated today; returns (company_id, company_share)."""
        type(self).n += 1
        n = self.n
        co = self.c.post("/api/insurance/companies", headers=self.h["admin"],
                         json={"name_en": f"Stmt Co {n}", "default_coverage_pct": 80}).json()["id"]
        cu = self.c.post("/api/customers", headers=self.h["admin"],
                         json={"name_en": f"Stmt Cust {n}", "phone": f"0180000{n:04d}", "address": "12 Nile Street"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cu}/policies", headers=self.h["admin"], json={"company_id": co}).json()["id"]
        sale = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000,
            "insurance_policy_id": pol, "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        return co, Decimal(str(sale.json()["insurance"]["company_share"]))

    def statement(self, co, **params):
        return self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h["admin"], params=params)

    def test_tc_ins_stmt_01_a_reversed_range_is_refused_not_answered_empty(self):
        """TC-INS-STMT-01: from after to is a 400 date_range_invalid, so no screen can read it as "nothing owed"."""
        co, _ = self.insured_company()
        today = clock.today()
        r = self.statement(co, **{"from": (today + timedelta(days=1)).isoformat(), "to": today.isoformat()})
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        self.assertEqual(body["code"], "date_range_invalid")
        self.assertIn("request_id", body)
        self.assertNotIn("totals", body, "a refused range must not answer with figures")

    def test_tc_ins_stmt_02_a_single_day_window_is_valid(self):
        """TC-INS-STMT-02: from equal to to reads that one day and is not mistaken for a reversed range."""
        co, share = self.insured_company()
        today = clock.today().isoformat()
        r = self.statement(co, **{"from": today, "to": today})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual((body["from"], body["to"]), (today, today))
        self.assertEqual(len(body["lines"]), 1, "the invoice booked today belongs to that day")
        self.assertEqual(Decimal(str(body["totals"]["claimed"])), share)

    def test_tc_ins_stmt_03_a_malformed_date_is_a_400_date_invalid(self):
        """TC-INS-STMT-03: dates stay strict YYYY-MM-DD."""
        co, _ = self.insured_company()
        for bad in ("01/12/2026", "2026-13-45", "yesterday"):
            r = self.statement(co, **{"from": bad})
            self.assertEqual(r.status_code, 400, (bad, r.text))
            self.assertEqual(r.json()["code"], "date_invalid", (bad, r.text))

    def test_tc_ins_stmt_04_a_window_before_any_claim_is_an_empty_statement(self):
        """TC-INS-STMT-04: an honest empty window stays a 200 with zero totals."""
        co, _ = self.insured_company()
        r = self.statement(co, **{"from": "2020-01-01", "to": "2020-12-31"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["lines"], [])
        self.assertEqual(set(body["totals"]), TOTAL_FIELDS)
        self.assertEqual({k: Decimal(str(v)) for k, v in body["totals"].items()}, {k: Decimal("0") for k in TOTAL_FIELDS})

    def test_tc_ins_stmt_05_a_window_that_covers_the_claim_returns_the_full_line_and_matching_totals(self):
        """TC-INS-STMT-05: every field the screen renders is there, and the totals equal the sum of the lines."""
        co, share = self.insured_company()
        today = clock.today()
        r = self.statement(co, **{"from": (today - timedelta(days=7)).isoformat(), "to": today.isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(len(body["lines"]), 1)
        line = body["lines"][0]
        self.assertEqual(set(line), LINE_FIELDS, "a field the statement table reads went missing")
        self.assertEqual(Decimal(str(line["company_share"])), share)
        self.assertEqual(Decimal(str(line["outstanding"])), share, "nothing has been received yet")
        self.assertEqual(Decimal(str(body["totals"]["claimed"])), Decimal(str(line["company_share"])))
        self.assertEqual(Decimal(str(body["totals"]["outstanding"])), Decimal(str(line["outstanding"])))
        self.assertEqual(body["company"]["id"], co)

    def test_tc_ins_stmt_06_an_unknown_company_is_still_404(self):
        """TC-INS-STMT-06: the range check does not change the missing-company answer."""
        r = self.statement(999999)
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "insurance_company_not_found")

    def test_tc_ins_stmt_07_the_statement_stays_owner_only(self):
        """TC-INS-STMT-07: another role is refused before any figures are built."""
        co, _ = self.insured_company()
        r = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h["delivery"])
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "role_forbidden")


if __name__ == "__main__":
    unittest.main()
