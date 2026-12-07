"""A company settlement's cash lands in one drawer; the claim it clears must belong to that branch (issue #1724).

Measured on b24466ab: a 100.00 claim from branch 1 settled with branch 2's drawer left branch 2's 1110 at -100.00,
branch 1's 1110 still at 100.00, and the company statement reading outstanding 0.00 - nothing warned.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_scope_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins_scope.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ClaimSettlement, Medicine, MedicineBatch, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

TODAY = None


class InsuranceSettlementBranchScopeTests(unittest.TestCase):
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
            # the owner is not tied to one branch: the point here is two drawers, not who may open them (#1725)
            db.query(User).filter(User.username == "admin").update({User.branch_id: None})
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # one open drawer per branch, written straight in: one person cannot hold two open shifts, and who may open
        # a drawer in a second branch is a different issue (#1725)
        cls.shifts = {}
        db = SessionLocal()
        try:
            admin_id = db.query(User).filter(User.username == "admin").first().id
            for branch in (1, 2):
                shift = Shift(branch_id=branch, opened_by=admin_id, opening_cash=100, status="open")
                db.add(shift)
                db.flush()
                cls.shifts[branch] = shift.id
            db.commit()
        finally:
            db.close()
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def insured_claim(self, branch, co=None):
        """An insured invoice in `branch` at 100% coverage; returns (company_id, what the company owes)."""
        type(self).n += 1
        n = self.n
        if co is None:
            co = self.c.post("/api/insurance/companies", headers=self.h,
                             json={"name_en": f"Scope Co {n}", "default_coverage_pct": 100}).json()["id"]
        cu = self.c.post("/api/customers", headers=self.h,
                         json={"name_en": f"Scope Cust {n}", "phone": f"0150000{n:04d}", "address": "12 Nile Street"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cu}/policies", headers=self.h, json={"company_id": co}).json()["id"]
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": branch, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000,
            "insurance_policy_id": pol, "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        # the app's clock is the pharmacy's day, which the demo database runs ahead of; read the sale's own date
        type(self).day = date.fromisoformat(sale.json()["created_at"][:10])
        return co, Decimal(str(sale.json()["insurance"]["company_share"]))

    def settle(self, co, amount, branch=None, method="bank"):
        body = {"amount": float(amount), "method": method}
        if branch is not None:
            body["branch_id"] = branch
            body["shift_id"] = self.shifts[branch]
        return self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.h, json=body)

    def insurance_receivable(self, branch):
        """1110's debit - credit for one branch over today."""
        day = getattr(self, "day", None) or date.today()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={day - timedelta(days=1)}&date_to={day + timedelta(days=1)}&branch_id={branch}",
                        headers=self.h).json()
        row = next((a for a in tb["accounts"] if a["code"] == "1110"), None)
        return Decimal(str(row["balance"])) if row else Decimal("0")

    def settlements_of(self, co):
        db = SessionLocal()
        try:
            return db.query(ClaimSettlement).filter(ClaimSettlement.company_id == co).all()
        finally:
            db.close()

    def test_a_drawer_settlement_cannot_clear_another_branchs_claim(self):
        """The measured case: branch 1's 100.00 claim paid into branch 2's drawer."""
        co, owed = self.insured_claim(branch=1)
        self.assertGreater(owed, 0)
        before_1, before_2 = self.insurance_receivable(1), self.insurance_receivable(2)
        r = self.settle(co, owed, branch=2, method="cash")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "settlement_branch_mismatch")
        self.assertEqual(self.settlements_of(co), [], "a refused settlement must book nothing")
        self.assertEqual(self.insurance_receivable(2), before_2, "branch 2 must not go negative on 1110")
        self.assertEqual(self.insurance_receivable(1), before_1, "branch 1 still holds the claim")

    def test_the_claim_can_still_be_settled_in_its_own_branch(self):
        co, owed = self.insured_claim(branch=1)
        before = self.insurance_receivable(1)
        r = self.settle(co, owed, branch=1, method="cash")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.insurance_receivable(1), before - owed)
        self.assertEqual(len(self.settlements_of(co)), 1)

    def test_a_settlement_with_no_drawer_still_nets_the_whole_company(self):
        """Bank and cheque money goes to the safe, not a drawer: it belongs to the shop and still nets the company."""
        co, owed = self.insured_claim(branch=2)
        r = self.settle(co, owed, method="bank")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.settlements_of(co)), 1)

    def test_a_drawer_can_settle_its_own_branch_when_the_company_owes_more_elsewhere(self):
        """Two claims, one per branch: branch 2's drawer clears branch 2's claim and cannot reach branch 1's."""
        co, owed1 = self.insured_claim(branch=1)
        _, owed2 = self.insured_claim(branch=2, co=co)
        before = self.insurance_receivable(1)
        self.assertEqual(self.settle(co, owed2, branch=2, method="cash").status_code, 200)
        over = self.settle(co, owed1, branch=2, method="cash")
        self.assertEqual(over.status_code, 400, over.text)
        self.assertEqual(over.json()["code"], "settlement_branch_mismatch")
        self.assertEqual(self.insurance_receivable(1), before, "branch 1 keeps the claim branch 2 could not clear")


if __name__ == "__main__":
    unittest.main()
