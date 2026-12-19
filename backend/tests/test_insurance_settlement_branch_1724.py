"""A company settlement taken into branch 2's drawer must bring down the receivable of the branch whose claim it paid
(#1724).

`settle` picks claims by company and never by branch, and `_claim_settlement_entries` booked the whole 1110 credit in
the branch that took the money. So a branch-1 claim settled at branch 2 left branch 2 with a negative insurance
receivable while branch 1 still showed the claim as owed: the company had paid and both branches were wrong about it.

The shape is the one #2006 gave customer payments: the allocation decides which branch's receivable comes down, and
1150 carries the difference between the drawer that took the money and the claim that carried the debt.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_settle_branch_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ClaimSettlementBranchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.c.post("/api/branches", headers=cls.admin, json={"name_en": "Second", "name_ar": "التاني", "code": "BR-2"})
        cls.b2 = next(b["id"] for b in cls.c.get("/api/branches", headers=cls.admin).json() if b.get("code") == "BR-2")
        cls.c.post("/api/users", headers=cls.admin, json={"username": "ph2", "password": "PharmPass123!",
                                                         "full_name_en": "Ph Two", "full_name_ar": "صيدلي",
                                                         "role": "pharmacist", "branch_id": cls.b2})
        cls.ph2 = login(cls.c, "ph2", "PharmPass123!")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _shift(self, headers, branch_id, opening=0.0):
        r = self.c.post("/api/shifts/open", headers=headers, json={"branch_id": branch_id, "opening_cash": opening})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _balances(self, branch_id):
        day = clock.today().isoformat()
        url = f"/api/ledger/trial-balance?date_from={day}&date_to={day}" + (f"&branch_id={branch_id}" if branch_id else "")
        r = self.c.get(url, headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return {row["code"]: Decimal(str(row["balance"])) for row in r.json()["accounts"]}

    def test_a_settlement_taken_at_branch_2_brings_down_branch_1s_receivable(self):
        self._shift(self.admin, 1)
        drawer = self._shift(self.ph2, self.b2)

        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "Co Branch", "default_coverage_pct": 0}).json()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "Cust Branch", "phone": "01200095555", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": "MB1", "coverage_pct": 100}).json()
        sale = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "cash", "amount_paid": 0,
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        share = Decimal(str(sale.json()["insurance"]["company_share"]))
        self.assertGreater(share, 0)
        self.assertAlmostEqual(self._balances(1)["1110"], share, places=2)

        # the seeded shop has its own sales today, so what this test asserts is the movement the settlement makes
        before = {1: self._balances(1), "b2": self._balances(self.b2), "shop": self._balances(None)}
        r = self.c.post(f"/api/insurance/companies/{co['id']}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash", "branch_id": self.b2, "shift_id": drawer})
        self.assertEqual(r.status_code, 200, r.text)
        after = {1: self._balances(1), "b2": self._balances(self.b2), "shop": self._balances(None)}
        z = Decimal("0")

        def delta(where, code):
            return after[where].get(code, z) - before[where].get(code, z)

        # the claim is paid: the receivable comes down in the branch that sold, and no branch carries it negative
        self.assertAlmostEqual(delta(1, "1110"), -share, places=2)
        self.assertAlmostEqual(delta("b2", "1110"), 0, places=2)
        self.assertAlmostEqual(delta("shop", "1110"), -share, places=2)
        # branch 2 holds money that belongs to branch 1, and the clearing account says so on both sides
        self.assertAlmostEqual(delta(1, "1150"), share, places=2)
        self.assertAlmostEqual(delta("b2", "1150"), -share, places=2)
        self.assertAlmostEqual(delta("shop", "1150"), 0, places=2)
        # the cash is in the drawer that took it, once
        self.assertAlmostEqual(delta("b2", "1000"), share, places=2)
        self.assertAlmostEqual(delta(1, "1000"), 0, places=2)
        self.assertAlmostEqual(delta("shop", "1000"), share, places=2)

if __name__ == "__main__":
    unittest.main()
