"""The gaps the #2649 merge audit named: opening balances, the merge endpoint's own guard, the rows that move
besides invoices and payments, a failure in the middle, and cents instead of whole pounds.

The existing `test_customers_merge.py` proves the happy path and the preview, and it counts invoices and payments.
These tests cover what it does not:

* the opening balance, whose three branches (both cards have one, only the source, only the target) had no test at
  all - `PartyOpeningBalance` does not appear in any test file;
* the inactive-card 409 from `POST /api/customers/merge` itself, not only from the preview;
* held carts, insurance policies and sale returns moving with the card, not only invoices and payments;
* a failure after the rows have started moving, proving both cards are untouched afterwards;
* cents and a negative opening balance instead of 250 / 100 / 30 / 5.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custmerge_gaps_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gaps.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (AuditLog, Customer, CustomerPayment, CustomerPolicy, HeldInvoice,  # noqa: E402
                        InsuranceCompany, PartyOpeningBalance, Sale, SaleReturn, User)
from app.modules.platform.seed import seed_database  # noqa: E402

DUMMY_SNAPSHOT = "0" * 64  # a non-empty snapshot, so the call reaches the guard the test is about


class CustomersMergeGapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="pharm", full_name_en="pharm", full_name_ar="pharm",
                        password_hash=hash_password("pw12345678"), role="pharmacist", branch_id=1, is_active=True))
            insurer = InsuranceCompany(name_en="Misr Insurance", name_ar="مصر للتأمين", is_active=True)
            db.add(insurer)
            db.commit()
            cls.insurer_id = insurer.id
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        cls.admin = cls.login("admin", "admin123")
        cls.pharm = cls.login("pharm", "pw12345678")
        cls.n = 0

    @classmethod
    def login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- fixtures ----------------------------------------------------------------------------------

    def mk(self, name="Same Person"):
        type(self).n += 1
        body = {"name_en": f"{name}{self.n}", "phone": f"0155001{self.n:04d}", "address": "Cairo"}
        r = self.c.post("/api/customers", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def db_do(self, fn):
        db = SessionLocal()
        try:
            out = fn(db)
            db.commit()
            return out
        finally:
            db.close()

    def sale(self, cid, invoice="M-1", total=100):
        def run(db):
            db.add(Sale(invoice_number=f"{invoice}-{cid}", branch_id=1, cashier_id=1, customer_id=cid,
                        subtotal=total, total_amount=total, amount_paid=total, payment_method="cash",
                        status="completed"))
        self.db_do(run)

    def payment(self, cid, amount=5):
        def run(db):
            db.add(CustomerPayment(customer_id=cid, branch_id=1, user_id=1, amount=amount, method="cash", note=""))
        self.db_do(run)

    def set_money(self, cid, debt=None, points=None):
        def run(db):
            row = db.get(Customer, cid)
            if debt is not None:
                row.debt_balance = debt
            if points is not None:
                row.loyalty_points = points
        self.db_do(run)

    def opening(self, cid, amount):
        def run(db):
            row = PartyOpeningBalance(kind="customer", party_id=cid, as_of=date(2025, 12, 1),
                                      amount=Decimal(str(amount)), created_by=1)
            db.add(row)
            db.flush()
            return row.id
        return self.db_do(run)

    def held(self, cid):
        def run(db):
            row = HeldInvoice(branch_id=1, customer_id=cid, payload="{}", item_count=0, estimated_total=0,
                              created_by=1)
            db.add(row)
            db.flush()
            return row.id
        return self.db_do(run)

    def policy(self, cid):
        def run(db):
            row = CustomerPolicy(customer_id=cid, company_id=self.insurer_id, member_no="M-1", is_active=True)
            db.add(row)
            db.flush()
            return row.id
        return self.db_do(run)

    def sale_return(self, cid):
        def run(db):
            row = SaleReturn(sale_id=None, branch_id=1, user_id=1, customer_id=cid, refund_method="cash",
                             refund_amount=Decimal("10.00"), reason="settled part of the balance")
            db.add(row)
            db.flush()
            return row.id
        return self.db_do(run)

    def deactivate(self, cid):
        def run(db):
            db.get(Customer, cid).is_active = False
        self.db_do(run)

    def card(self, cid):
        db = SessionLocal()
        try:
            row = db.get(Customer, cid)
            return {"is_active": bool(row.is_active), "debt": row.debt_balance, "points": row.loyalty_points}
        finally:
            db.close()

    def openings(self, cid):
        db = SessionLocal()
        try:
            rows = db.query(PartyOpeningBalance).filter_by(kind="customer", party_id=cid).all()
            return sorted((r.id, Decimal(str(r.amount))) for r in rows)
        finally:
            db.close()

    def rows_pointing_at(self, cid):
        db = SessionLocal()
        try:
            return {
                "sales": db.query(Sale).filter(Sale.customer_id == cid).count(),
                "payments": db.query(CustomerPayment).filter(CustomerPayment.customer_id == cid).count(),
                "policies": db.query(CustomerPolicy).filter(CustomerPolicy.customer_id == cid).count(),
                "held": db.query(HeldInvoice).filter(HeldInvoice.customer_id == cid).count(),
                "returns": db.query(SaleReturn).filter(SaleReturn.customer_id == cid).count(),
            }
        finally:
            db.close()

    def audit_rows(self, cid):
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(AuditLog.action == "CUSTOMER_MERGED",
                                             AuditLog.entity_id == str(cid)).count()
        finally:
            db.close()

    def preview(self, source, target):
        return self.c.post("/api/customers/merge/preview", headers=self.admin,
                           json={"source_id": source, "target_id": target})

    def do_merge(self, source, target, snapshot, headers=None):
        return self.c.post("/api/customers/merge", headers=headers or self.admin,
                           json={"source_id": source, "target_id": target, "snapshot": snapshot})

    def merge_with_preview(self, source, target):
        snap = self.preview(source, target).json()["snapshot"]
        r = self.do_merge(source, target, snap)
        self.assertEqual(r.status_code, 200, r.text)
        return r

    # --- 1. the opening balance, all three branches ------------------------------------------------

    def test_TC_CUST_MRG_GAP_01_two_opening_balances_are_added_into_one_row(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        src_row = self.opening(a["id"], "250.00")
        tgt_row = self.opening(b["id"], "100.00")
        self.merge_with_preview(a["id"], b["id"])
        self.assertEqual(self.openings(a["id"]), [])                      # the source's row is gone
        self.assertEqual(self.openings(b["id"]), [(tgt_row, Decimal("350.00"))])  # the target's row carries the sum
        self.assertNotIn(src_row, [row_id for row_id, _ in self.openings(b["id"])])

    def test_TC_CUST_MRG_GAP_02_an_opening_balance_on_the_source_only_moves_to_the_target(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        src_row = self.opening(a["id"], "175.50")
        self.merge_with_preview(a["id"], b["id"])
        self.assertEqual(self.openings(a["id"]), [])
        self.assertEqual(self.openings(b["id"]), [(src_row, Decimal("175.50"))])  # same row, same amount, new owner

    def test_TC_CUST_MRG_GAP_03_an_opening_balance_on_the_target_only_is_left_alone(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        tgt_row = self.opening(b["id"], "90.25")
        self.merge_with_preview(a["id"], b["id"])
        self.assertEqual(self.openings(a["id"]), [])
        self.assertEqual(self.openings(b["id"]), [(tgt_row, Decimal("90.25"))])

    # --- 2. the merge endpoint's own inactive guard ------------------------------------------------

    def test_TC_CUST_MRG_GAP_04_the_merge_endpoint_refuses_an_inactive_source(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.sale(a["id"], "INV")
        self.deactivate(a["id"])
        r = self.do_merge(a["id"], b["id"], DUMMY_SNAPSHOT)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json().get("code"), "customer_merge_inactive_card")
        self.assertIn("source", r.json().get("detail", ""))
        self.assertFalse(self.card(a["id"])["is_active"])
        self.assertTrue(self.card(b["id"])["is_active"])
        self.assertEqual(self.rows_pointing_at(a["id"])["sales"], 1)   # nothing moved
        self.assertEqual(self.rows_pointing_at(b["id"])["sales"], 0)
        self.assertEqual(self.audit_rows(a["id"]), 0)

    def test_TC_CUST_MRG_GAP_05_the_merge_endpoint_refuses_an_inactive_target(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.sale(a["id"], "INV")
        self.deactivate(b["id"])
        r = self.do_merge(a["id"], b["id"], DUMMY_SNAPSHOT)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json().get("code"), "customer_merge_inactive_card")
        self.assertIn("target", r.json().get("detail", ""))
        self.assertTrue(self.card(a["id"])["is_active"])
        self.assertEqual(self.rows_pointing_at(a["id"])["sales"], 1)
        self.assertEqual(self.audit_rows(a["id"]), 0)

    # --- 3. the rows that move besides invoices and payments ---------------------------------------

    def test_TC_CUST_MRG_GAP_06_held_carts_policies_and_returns_move_with_the_card(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.sale(a["id"], "INV")
        self.payment(a["id"])
        self.held(a["id"])
        self.policy(a["id"])
        self.sale_return(a["id"])
        self.assertEqual(self.rows_pointing_at(a["id"]),
                         {"sales": 1, "payments": 1, "policies": 1, "held": 1, "returns": 1})
        self.merge_with_preview(a["id"], b["id"])
        self.assertEqual(self.rows_pointing_at(a["id"]),
                         {"sales": 0, "payments": 0, "policies": 0, "held": 0, "returns": 0})
        self.assertEqual(self.rows_pointing_at(b["id"]),
                         {"sales": 1, "payments": 1, "policies": 1, "held": 1, "returns": 1})

    # --- 4. a failure in the middle ----------------------------------------------------------------

    def test_TC_CUST_MRG_GAP_07_a_failure_after_the_rows_started_moving_leaves_both_cards_untouched(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.sale(a["id"], "INV")
        self.payment(a["id"])
        opening = self.opening(a["id"], "40.00")
        self.set_money(a["id"], debt=Decimal("250.00"), points=30)
        self.set_money(b["id"], debt=Decimal("100.00"), points=5)
        snap = self.preview(a["id"], b["id"]).json()["snapshot"]

        from app.modules.customers import customers_merge
        real_move = customers_merge._move_rows

        def half_done(db, source, target):
            real_move(db, source, target)   # every row now points at the target ...
            raise RuntimeError("disk full")  # ... and then the merge dies before the balances and the commit

        with patch.object(customers_merge, "_move_rows", half_done):
            r = self.do_merge(a["id"], b["id"], snap)

        self.assertEqual(r.status_code, 500, r.text)
        self.assertEqual(self.card(a["id"]), {"is_active": True, "debt": Decimal("250.00"), "points": 30})
        self.assertEqual(self.card(b["id"]), {"is_active": True, "debt": Decimal("100.00"), "points": 5})
        self.assertEqual(self.rows_pointing_at(a["id"]),
                         {"sales": 1, "payments": 1, "policies": 0, "held": 0, "returns": 0})
        self.assertEqual(self.rows_pointing_at(b["id"]),
                         {"sales": 0, "payments": 0, "policies": 0, "held": 0, "returns": 0})
        self.assertEqual(self.openings(a["id"]), [(opening, Decimal("40.00"))])
        self.assertEqual(self.openings(b["id"]), [])
        self.assertEqual(self.audit_rows(a["id"]), 0)

    # --- 5. cents, not whole pounds ----------------------------------------------------------------

    def test_TC_CUST_MRG_GAP_08_cents_add_exactly_and_a_negative_opening_balance_is_kept(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.set_money(a["id"], debt=Decimal("250.55"), points=30)
        self.set_money(b["id"], debt=Decimal("100.44"), points=5)
        self.opening(a["id"], "-125.75")   # a credit balance carried from the old books
        self.opening(b["id"], "200.25")
        r = self.merge_with_preview(a["id"], b["id"])
        # the write is Decimal arithmetic, so the cent is exact and nothing is rounded through a float
        self.assertEqual(self.card(b["id"])["debt"], Decimal("350.99"))
        self.assertEqual(self.card(a["id"])["debt"], Decimal("0.00"))
        self.assertEqual(self.card(b["id"])["points"], 35)
        self.assertEqual([amount for _, amount in self.openings(b["id"])], [Decimal("74.50")])
        self.assertEqual(self.openings(a["id"]), [])
        # and the preview the admin read beforehand said the same thing
        self.assertEqual(Decimal(str(r.json()["after"]["debt"])), Decimal("350.99"))


if __name__ == "__main__":
    unittest.main()
