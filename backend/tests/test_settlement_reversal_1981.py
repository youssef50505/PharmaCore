"""#1981 - a settlement can be reversed, so a bounced cheque does not leave the books holding money that never came.

A company pays a claim with a cheque. The cheque bounces. Until now there was no call that could put the money back:
`settle()` was the only writer of `ClaimSettlement` and `settled_amount`, nothing decremented either, and every route
that would have reversed it answered 404. The bank carried the amount it never received and the receivable was short
by the same figure, permanently.

The reversal keeps the settlement in the history (the row stays, marked and reasoned), reverses the bank/drawer leg in
the ledger on the day of the reversal, and the claim's settled figure is read from its live allocation rows, so
`settled_amount` and `outstanding` follow the rows instead of an increment that can drift.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reverse1981_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, ClaimSettlement, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def q2(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"))


class SettlementReversalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharmacist", "pharma123")
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        shift = cls.c.post("/api/shifts/open", headers=cls.pharm,
                           json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 100})
        assert shift.status_code == 200, shift.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- helpers ----------------------------------------------------------------------------------------------
    def balances(self) -> dict:
        day = clock.today().isoformat()
        r = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return {a["code"]: q2(a["balance"]) for a in r.json()["accounts"]}

    def insured_sale(self, coverage: str = "50"):
        """A company, a customer with a policy, and one insured sale. Returns (company_id, claim_id, share)."""
        tag = str(len(self.c.get("/api/insurance/companies", headers=self.admin).json()))
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": f"Bounce Co {tag}", "default_coverage_pct": float(coverage)}).json()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": f"Bounce Cust {tag}", "phone": f"0110000{tag.zfill(4)}",
                               "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"]}).json()
        sale = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "insurance_policy_id": pol["id"], "payment_method": "cash",
            "amount_paid": float(self.price), "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        block = sale.json()["insurance"]
        return co["id"], block, q2(block["company_share"])

    def settle(self, company_id: int, amount: Decimal, method: str = "cheque"):
        return self.c.post(f"/api/insurance/companies/{company_id}/settlements", headers=self.admin,
                           json={"amount": float(amount), "method": method, "reference": "CHQ-77"})

    def reverse(self, company_id: int, settlement_id: int, reason: str = "cheque bounced", headers=None):
        return self.c.post(f"/api/insurance/companies/{company_id}/settlements/{settlement_id}/reverse",
                           headers=headers or self.admin, json={"reason": reason})

    def statement(self, company_id: int) -> dict:
        r = self.c.get(f"/api/insurance/companies/{company_id}/statement", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # --- the defect -------------------------------------------------------------------------------------------
    def test_a_bounced_cheque_is_reversed_and_both_legs_go_back(self):
        company_id, block, share = self.insured_sale()
        claim_id = block["claim_id"] if "claim_id" in block else None
        before = self.balances()
        half = q2(share / 2)

        st = self.settle(company_id, half)
        self.assertEqual(st.status_code, 200, st.text)
        sid = st.json()["id"]
        after_settle = self.balances()
        self.assertEqual(q2(after_settle["1010"]) - q2(before["1010"]), half, "the cheque is banked")
        self.assertEqual(q2(before["1110"]) - q2(after_settle["1110"]), half, "the receivable came down by the same")

        body = self.statement(company_id)
        self.assertEqual(q2(body["totals"]["settled"]), half, body["totals"])
        self.assertEqual(q2(body["totals"]["outstanding"]), q2(share - half), body["totals"])

        rv = self.reverse(company_id, sid)
        self.assertEqual(rv.status_code, 200, rv.text)
        self.assertTrue(rv.json()["reversed"], rv.json())

        after_reverse = self.balances()
        self.assertEqual(q2(after_reverse["1010"]), q2(before["1010"]),
                         "the bank must not keep money that never arrived")
        self.assertEqual(q2(after_reverse["1110"]), q2(before["1110"]),
                         "the company owes the whole claim again")

        body = self.statement(company_id)
        self.assertEqual(q2(body["totals"]["settled"]), Decimal("0.00"), body["totals"])
        self.assertEqual(q2(body["totals"]["outstanding"]), share, body["totals"])

        # the settlement is history, not a deletion
        kept = [s for s in body["settlements"] if s["id"] == sid]
        self.assertEqual(len(kept), 1, "the reversed settlement must stay in the statement")
        self.assertTrue(kept[0]["reversed_at"], kept[0])
        self.assertEqual(kept[0]["reversal_reason"], "cheque bounced", kept[0])

        # settled_amount follows the live allocation rows, not an increment
        db = SessionLocal()
        try:
            row = db.get(ClaimSettlement, sid)
            self.assertIsNotNone(row.reversed_at)
            if claim_id is not None:
                from app.models import SaleClaim
                self.assertEqual(q2(db.get(SaleClaim, claim_id).settled_amount), Decimal("0.00"))
        finally:
            db.close()

    def test_a_reversal_without_a_reason_is_refused(self):
        company_id, _block, share = self.insured_sale()
        sid = self.settle(company_id, q2(share / 2)).json()["id"]
        r = self.c.post(f"/api/insurance/companies/{company_id}/settlements/{sid}/reverse",
                        headers=self.admin, json={"reason": "   "})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "settlement_reason_required", r.text)
        self.assertEqual(q2(self.statement(company_id)["totals"]["settled"]), q2(share / 2),
                         "a refused reversal changes nothing")

    def test_a_settlement_is_reversed_once(self):
        company_id, _block, share = self.insured_sale()
        sid = self.settle(company_id, q2(share / 2)).json()["id"]
        self.assertEqual(self.reverse(company_id, sid).status_code, 200)
        again = self.reverse(company_id, sid)
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["code"], "settlement_already_reversed", again.text)

    def test_only_the_owner_can_reverse(self):
        company_id, _block, share = self.insured_sale()
        sid = self.settle(company_id, q2(share / 2)).json()["id"]
        r = self.reverse(company_id, sid, headers=self.pharm)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(q2(self.statement(company_id)["totals"]["settled"]), q2(share / 2))

    def test_the_reversal_is_audited(self):
        company_id, _block, share = self.insured_sale()
        sid = self.settle(company_id, q2(share / 2)).json()["id"]
        self.assertEqual(self.reverse(company_id, sid, reason="stop payment").status_code, 200)
        db = SessionLocal()
        try:
            row = (db.query(AuditLog)
                   .filter(AuditLog.action == "CLAIM_SETTLEMENT_REVERSED", AuditLog.entity_id == str(company_id))
                   .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(row, "a reversal must leave an audit row")
            self.assertIn("stop payment", row.details or "")
        finally:
            db.close()
