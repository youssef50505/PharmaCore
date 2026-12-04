"""Opening balances per supplier and per customer: reconciliation matches after the first-day step, posting twice never
doubles, a different amount needs the audited correction, owner only."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_opp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import AuditLog, Branch, Customer, OpeningBalance, Supplier, User  # noqa: E402

pytestmark = pytest.mark.skipif(os.environ.get("PYTEST_XDIST_WORKER") is not None,
                                reason="single-process only: setUpClass rebuilds the shared database")

AS_OF = "2026-12-01"


class PartyOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            b = Branch(name_en="Main", name_ar="الرئيسي", code="B1", is_main=True)
            db.add(b)
            db.flush()
            db.add(User(username="admin", full_name_en="O", full_name_ar="م", password_hash=hash_password("admin123"), role="admin", branch_id=b.id))
            db.add(User(username="cashier", full_name_en="C", full_name_ar="ك", password_hash=hash_password("cash123"), role="cashier", branch_id=b.id))
            db.add_all([Supplier(name_en="Nile Pharma", name_ar="النيل", balance_due=0), Supplier(name_en="Delta Med", name_ar="دلتا", balance_due=0)])
            db.add_all([Customer(name_en="Mona", name_ar="منى", phone="01000000001", debt_balance=0),
                        Customer(name_en="Omar", name_ar="عمر", phone="01000000002", debt_balance=0),
                        Customer(name_en="Hand Typed", name_ar="يدوي", phone="01000000003", debt_balance=250)])  # debt typed by hand on the card
            db.commit()
            cls.s1, cls.s2 = [s.id for s in db.query(Supplier).order_by(Supplier.id)]
            cls.c1, cls.c2, cls.c3 = [c.id for c in db.query(Customer).order_by(Customer.id)]
        finally:
            db.close()
        cls.c = TestClient(app)
        t = lambda u, p: {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.h, cls.cashier = t("admin", "admin123"), t("cashier", "cash123")

    def rec(self):
        return self.c.get("/api/ledger/reconciliation", headers=self.h).json()

    def post(self, **kw):
        return self.c.post("/api/ledger/opening-balances/parties", headers=self.h, json={"as_of": AS_OF, **kw})

    def test_1_before_the_step_the_hand_typed_debt_is_a_difference(self):
        r = self.rec()
        self.assertEqual(r["receivables"]["difference"], -250.0)
        self.assertFalse(r["receivables"]["matches"])

    def test_2_step_posts_and_reconciliation_matches(self):
        r = self.post(suppliers=[{"id": self.s1, "amount": 1200.5}, {"id": self.s2, "amount": 300}],
                      customers=[{"id": self.c1, "amount": 80}, {"id": self.c2, "amount": 20.25}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["created"], r.json()["suppliers_added"], r.json()["customers_added"]), (4, 1500.5, 100.25))
        rec = self.rec()
        self.assertEqual(rec["payables"]["ledger"], 1500.5)
        self.assertEqual(rec["payables"]["suppliers"], 1500.5)
        self.assertTrue(rec["payables"]["matches"])
        self.assertEqual(rec["receivables"]["ledger"], 100.25)
        self.assertEqual(rec["receivables"]["customers"], 350.25)  # still includes the 250 typed by hand
        self.assertTrue(rec["balance_sheet_balanced"])
        self.assertTrue(rec["opening_balances_recorded"])

    def test_3_posting_again_is_idempotent(self):
        before = self.c.get("/api/ledger/opening-balances", headers=self.h).json()["version"]
        r = self.post(suppliers=[{"id": self.s1, "amount": 1200.5}], customers=[{"id": self.c1, "amount": 80}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["created"], r.json()["skipped"], r.json()["version"]), (0, 2, None))
        self.assertEqual(self.c.get("/api/ledger/opening-balances", headers=self.h).json()["version"], before)
        self.assertEqual(self.rec()["payables"]["suppliers"], 1500.5)

    def test_4_a_different_amount_is_refused_and_nothing_is_saved(self):
        r = self.post(suppliers=[{"id": self.s1, "amount": 999}, {"id": self.s2, "amount": 300}], customers=[])
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "opening_already_recorded")
        self.assertEqual(self.rec()["payables"]["ledger"], 1500.5)

    def test_5_hand_typed_debt_can_be_adopted_without_doubling(self):
        r = self.post(suppliers=[], customers=[{"id": self.c3, "amount": 250}], already_in_balance=True)
        self.assertEqual(r.status_code, 200, r.text)
        rec = self.rec()
        self.assertEqual((rec["receivables"]["ledger"], rec["receivables"]["customers"]), (350.25, 350.25))
        self.assertTrue(rec["receivables"]["matches"])
        too_much = self.post(suppliers=[], customers=[{"id": self.c2, "amount": 9999}], already_in_balance=True)
        self.assertEqual(too_much.status_code, 409)

    def test_6_correction_needs_reason_changes_balance_and_is_audited(self):
        body = {"kind": "supplier", "party_id": self.s2, "amount": 350}
        c = lambda **kw: self.c.post("/api/ledger/opening-balances/parties/correct", headers=self.h, json={**body, **kw})
        self.assertEqual(c(reason="x").status_code, 422)  # reason too short
        r = c(reason="invoice found in the drawer")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["balance"], 350.0)
        rec = self.rec()
        self.assertEqual((rec["payables"]["ledger"], rec["payables"]["suppliers"]), (1550.5, 1550.5))
        db = SessionLocal()
        try:
            a = db.query(AuditLog).filter(AuditLog.action == "OPENING_PARTY_BALANCE_CORRECTED").one()
            self.assertEqual(a.severity, "warning")
            self.assertIn("300.0 -> 350.0", a.details)
            self.assertIn("invoice found", a.details)
            self.assertGreaterEqual(db.query(OpeningBalance).count(), 12)  # versions kept
        finally:
            db.close()

    def test_7_correction_cannot_take_a_balance_below_zero(self):
        db = SessionLocal()
        try:
            db.query(Supplier).filter(Supplier.id == self.s2).update({"balance_due": 10})  # most of it was paid since
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/ledger/opening-balances/parties/correct", headers=self.h,
                        json={"kind": "supplier", "party_id": self.s2, "amount": 100, "reason": "wrong figure"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "opening_balance_negative"))

    def test_8_aggregate_put_cannot_overwrite_itemised_totals(self):
        cur = self.c.get("/api/ledger/opening-balances", headers=self.h).json()
        keep = {k: cur[k] for k in ("cash", "bank", "inventory", "receivables", "insurance_receivables", "payables")}
        ok = self.c.put("/api/ledger/opening-balances", headers=self.h, json={"as_of": AS_OF, **keep, "cash": 700})
        self.assertEqual(ok.status_code, 200, ok.text)
        bad = self.c.put("/api/ledger/opening-balances", headers=self.h, json={"as_of": AS_OF, **keep, "payables": 0})
        self.assertEqual((bad.status_code, bad.json()["code"]), (409, "opening_itemised"))

    def test_9_owner_only_and_wrong_date_and_unknown_party(self):
        denied = self.c.post("/api/ledger/opening-balances/parties", headers=self.cashier, json={"as_of": AS_OF, "suppliers": [], "customers": []})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.post(suppliers=[], customers=[{"id": 99999, "amount": 5}]).status_code, 404)
        r = self.c.post("/api/ledger/opening-balances/parties", headers=self.h,
                        json={"as_of": "2026-11-01", "suppliers": [{"id": self.s1, "amount": 1}], "customers": []})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "opening_as_of_mismatch"))
        self.assertEqual(self.post(suppliers=[{"id": self.s1, "amount": 1}, {"id": self.s1, "amount": 1}], customers=[]).status_code, 422)


if __name__ == "__main__":
    unittest.main()
