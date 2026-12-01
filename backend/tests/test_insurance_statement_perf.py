"""Insurance statement: a fixed number of queries however many claims the company has.

The statement used to fetch the sale and then the customer of every claim one by one (db.get per claim),
so a company with a year of insured invoices paid two extra queries per line and the page got slower the
longer the pharmacy used the system. The settlements also lazy-loaded their allocations one query each.
These tests pin the count. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_insurance_perf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (ClaimSettlement, ClaimSettlementAllocation, Customer, InsuranceCompany,  # noqa: E402
                        Sale, SaleClaim, User)
from app.modules.platform.seed import seed_database  # noqa: E402

BIG = 300          # claims on the company's statement
QUERY_BUDGET = 12  # the statement's fixed cost, with room for auth and a couple of extra loads


class InsuranceStatementPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            cls.admin_id, cls.branch_id = admin.id, admin.branch_id
            company = InsuranceCompany(name_en="Perf Health", name_ar="صحة", kind="insurer",
                                       default_coverage_pct=80.0, is_active=True)
            customer = Customer(name_en="Member One", name_ar="عضو", phone="01000000088", address="12 Nile St")
            db.add_all([company, customer])
            db.flush()
            cls.company_id, cls.customer_id = company.id, customer.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.created_sales: list = []
        self.created_settlements: list = []
        self.invoice_n = getattr(type(self), "_invoice_n", 0)

    def tearDown(self):
        """Remove only the rows this test wrote: the seeded database has sales of its own that must stay."""
        db = SessionLocal()
        try:
            if self.created_settlements:  # allocations first: they reference both settlements and claims
                ids = self.created_settlements
                db.query(ClaimSettlementAllocation).filter(
                    ClaimSettlementAllocation.settlement_id.in_(ids)).delete(synchronize_session=False)
                db.query(ClaimSettlement).filter(ClaimSettlement.id.in_(ids)).delete(synchronize_session=False)
            if self.created_sales:
                ids = self.created_sales
                db.query(SaleClaim).filter(SaleClaim.sale_id.in_(ids)).delete(synchronize_session=False)
                db.query(Sale).filter(Sale.id.in_(ids)).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    # ---------------------------------------------------------------- helpers
    def _claims(self, n, share=80.0):
        """n insured invoices written straight to the database, so a big statement costs no API calls to build."""
        db = SessionLocal()
        try:
            for _ in range(n):
                self.invoice_n += 1
                type(self)._invoice_n = self.invoice_n
                sale = Sale(invoice_number=f"INS-{self.company_id}-{self.invoice_n:05d}", branch_id=self.branch_id,
                            cashier_id=self.admin_id, customer_id=self.customer_id, subtotal=100.0,
                            total_amount=100.0, amount_paid=20.0, payment_method="cash", status="completed",
                            customer_name="Member One", customer_phone="01000000088")
                db.add(sale)
                db.flush()
                db.add(SaleClaim(sale_id=sale.id, company_id=self.company_id, member_no="M-77",
                                 coverage_pct=80.0, company_share=share, customer_share=100.0 - share))
                self.created_sales.append(sale.id)
            db.commit()
        finally:
            db.close()

    def _settlement(self, amount, claim_ids):
        """One received payment allocated to claims, written straight to the database."""
        db = SessionLocal()
        try:
            s = ClaimSettlement(company_id=self.company_id, amount=amount, method="bank",
                                reference="TR-1", note="", user_id=self.admin_id)
            db.add(s)
            db.flush()
            each = round(amount / len(claim_ids), 2)
            for cid in claim_ids:
                db.add(ClaimSettlementAllocation(settlement_id=s.id, claim_id=cid, amount=each))
            db.commit()
            self.created_settlements.append(s.id)
            return s.id
        finally:
            db.close()

    def _statement(self):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        t0 = time.perf_counter()
        try:
            r = self.c.get(f"/api/insurance/companies/{self.company_id}/statement", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        elapsed = time.perf_counter() - t0
        self.assertEqual(200, r.status_code, r.text)
        return r.json(), n["v"], elapsed

    def _claim_ids(self):
        db = SessionLocal()
        try:
            return [cid for (cid,) in db.query(SaleClaim.id).filter(SaleClaim.company_id == self.company_id).all()]
        finally:
            db.close()

    # ------------------------------------------------------------------ tests
    def test_query_count_does_not_grow_with_the_claims(self):
        self._claims(5)
        small, small_q, _ = self._statement()
        self._claims(BIG - 5)
        big, big_q, big_t = self._statement()
        self.assertEqual(5, len(small["lines"]))
        self.assertEqual(BIG, len(big["lines"]))
        self.assertEqual(small_q, big_q, f"{small_q} queries for 5 claims but {big_q} for {BIG}")
        self.assertLessEqual(big_q, QUERY_BUDGET, f"{big_q} queries for {BIG} claims")
        self.assertLess(big_t, 2.0, f"{BIG} claims took {big_t:.2f}s")

    def test_settlement_allocations_do_not_cost_a_query_each(self):
        self._claims(9)
        ids = self._claim_ids()
        for k in range(3):  # three payments, each split over three claims
            self._settlement(240.0, ids[k * 3:(k + 1) * 3])
        stmt, q, _ = self._statement()
        self.assertEqual(3, len(stmt["settlements"]))
        self.assertEqual(3, len(stmt["settlements"][0]["allocations"]))
        self.assertEqual(9, sum(len(s["allocations"]) for s in stmt["settlements"]))
        self.assertLessEqual(q, QUERY_BUDGET, f"9 claims and 3 settlements used {q} queries")

    def test_lines_and_totals_stay_exact(self):
        self._claims(3, share=80.0)
        ids = self._claim_ids()
        self._settlement(100.0, ids[:2])  # 50 on the first claim, 50 on the second
        db = SessionLocal()
        try:  # what the settle endpoint would have written
            first = db.get(SaleClaim, ids[0])
            first.settled_amount = 50.0
            second = db.get(SaleClaim, ids[1])
            second.settled_amount = 50.0
            db.commit()
        finally:
            db.close()
        stmt, _, _ = self._statement()
        self.assertEqual(240.0, stmt["totals"]["claimed"])
        self.assertEqual(100.0, stmt["totals"]["settled"])
        self.assertEqual(140.0, stmt["totals"]["outstanding"])
        line = stmt["lines"][0]
        self.assertEqual("INS-%d-00001" % self.company_id, line["invoice_number"])
        self.assertEqual("Member One", line["customer"])
        self.assertEqual("M-77", line["member_no"])
        self.assertEqual(100.0, line["invoice_total"])
        self.assertEqual(80.0, line["company_share"])
        self.assertEqual(50.0, line["settled"])
        self.assertEqual(30.0, line["outstanding"])


if __name__ == "__main__":
    unittest.main()
