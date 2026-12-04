"""The branch's books have to see the cash a company paid into that branch's drawer. The drawer's expected cash counts
it and the daily closing counts it, so the branch journal must count it too; otherwise the branch's cash account and
the branch's drawers disagree by that money, and nothing points at the settlement as the reason."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ledger_settle_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'l.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class BranchClaimSettlementLedgerTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def close_drawer(self, shift_id):
        db = SessionLocal()
        try:
            expected = shift_figures(db, db.get(Shift, shift_id))["expected_cash"]
        finally:
            db.close()
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.admin, json={"counted_cash": expected})
        self.assertEqual(r.status_code, 200, r.text)

    def insured_sale(self, tag="1"):
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": f"Co{tag}", "default_coverage_pct": 0}).json()
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"Cust{tag}", "phone": f"0120006{str(tag).zfill(4)}", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": f"M{tag}", "coverage_pct": 100}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "cash", "amount_paid": 0,
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return co["id"], Decimal(str(r.json()["insurance"]["company_share"]))

    def test_cash_settlement_into_a_branch_drawer_reaches_that_branch_cash_account(self):
        shift = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 0}).json()
        co, share = self.insured_sale("1")
        self.assertGreater(share, 0)
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash", "branch_id": 1, "shift_id": shift["id"]})
        self.assertEqual(r.status_code, 200, r.text)

        db = SessionLocal()
        try:
            today = clock.today()
            branch_entries = [e for e in ledger.journal(db, today, today, branch_id=1) if e["source"] == "claim_settlements"]
            shop_entries = [e for e in ledger.journal(db, today, today) if e["source"] == "claim_settlements"]
        finally:
            db.close()

        self.assertEqual(len(branch_entries), 1, "the branch journal has no entry for the company cash that went into its drawer")
        debit_1000 = sum((d for a, d, _c in branch_entries[0]["lines"] if a == "1000"), Decimal("0"))
        credit_1110 = sum((c for a, _d, c in branch_entries[0]["lines"] if a == "1110"), Decimal("0"))
        self.assertEqual(debit_1000, share)
        self.assertEqual(credit_1110, share)
        # the shop-wide journal counts the same money once, not twice
        self.assertEqual(len(shop_entries), 1)
        self.close_drawer(shift["id"])

    def test_the_branch_cash_flow_report_shows_the_company_cash(self):
        def claim_inflow():
            db = SessionLocal()
            try:
                flow = ledger.cash_flow(db, clock.today(), clock.today(), branch_id=1)
            finally:
                db.close()
            row = next((x for x in flow["lines"] if x["source"] == "claim_settlements"), None)
            return Decimal(str(row["inflow"])) if row else Decimal("0")

        before = claim_inflow()
        so = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(so.status_code, 200, so.text)
        shift = so.json()
        co, share = self.insured_sale("2")
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash", "branch_id": 1, "shift_id": shift["id"]})
        self.assertEqual(r.status_code, 200, r.text)
        after = claim_inflow()
        self.assertEqual(after - before, share, "the branch cash flow report does not show the company cash that went into its drawer")
        self.close_drawer(shift["id"])
