"""Finance summary: a company settlement paid into a branch's drawer is money in for that branch.

The ledger already books such a settlement to the branch whose drawer took the cash (branch_id is set only when the
cash went into a drawer); a branch-filtered summary left every settlement out, so the branch's cash in and its
ledger cash did not tie. Each case compares against the same view with no settlement at all, because the seeded
sales also bring cash in.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finclaim_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'finclaim.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, ClaimSettlement, Expense, InsuranceCompany, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class FinanceBranchClaimSettlementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Expense).delete()
            cls.admin = db.query(User).filter(User.username == "admin").first().id
            cls.bid = db.query(Branch).order_by(Branch.id).first().id
            company = InsuranceCompany(name_en="Nile Insurance", name_ar="نايل للتأمين", kind="insurer")
            db.add(company)
            db.commit()
            cls.company = company.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def cash_net(self, branch_id, settlement=None):
        """The summary's cash net with exactly one settlement (or none) in the day."""
        db = SessionLocal()
        try:
            db.query(ClaimSettlement).delete()
            if settlement:
                amount, settle_branch, method = settlement
                db.add(ClaimSettlement(company_id=self.company, amount=amount, method=method, user_id=self.admin,
                                       branch_id=settle_branch, created_at=clock.now()))
            db.commit()
        finally:
            db.close()
        qs = "?days=30" + (f"&branch_id={branch_id}" if branch_id else "")
        r = self.c.get("/api/finance/summary" + qs, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["pnl"]["cash_net"]

    def test_branch_view_counts_the_settlement_paid_into_its_drawer(self):
        base = self.cash_net(self.bid)
        got = self.cash_net(self.bid, (500, self.bid, "cash"))
        self.assertAlmostEqual(got - base, 500.0, places=2)

    def test_branch_view_leaves_out_a_settlement_with_no_drawer(self):
        base = self.cash_net(self.bid)
        got = self.cash_net(self.bid, (300, None, "bank"))
        self.assertAlmostEqual(got - base, 0.0, places=2)

    def test_shop_view_counts_both(self):
        base = self.cash_net(None)
        self.assertAlmostEqual(self.cash_net(None, (500, self.bid, "cash")) - base, 500.0, places=2)
        self.assertAlmostEqual(self.cash_net(None, (300, None, "bank")) - base, 300.0, places=2)


if __name__ == "__main__":
    unittest.main()
