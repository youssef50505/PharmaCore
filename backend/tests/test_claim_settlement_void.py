"""A settlement can be reversed when the money never arrived (#1981).

Measured before this fix: an insurer at 80%, one insured sale of 200.00 (claim 160.00), a cheque settlement of 100.00
with reference CHQ-77. The cheque bounces, and there was nothing to call - DELETE, void, reverse, a PUT of 0, a
negative amount - so the state stayed settled 100.00, outstanding 60.00, bank 100.00, receivables 60.00. The claim
was closed for good and the next settlement could only collect 60.00, so 100.00 of money the shop never received sat
in the bank balance and was gone from the receivable.

The reversal puts the money back on the claim and drops the bank leg, and it keeps the row with the reason and the
author. These tests talk to the API only, so they prove the route exists and the books move - not that a helper does.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_claimvoid_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (AccountingPeriodClose, AuditLog, ClaimSettlement, Medicine, MedicineBatch, Shift,  # noqa: E402
                        ShiftMember, SystemSetting)
from app.modules.platform.seed import seed_database  # noqa: E402


class ClaimSettlementVoidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="INSURED-ITEM", name_ar="صنف تأمين", barcode="CV-INS-01", purchase_price=100,
                           selling_price=200, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            cls.med_id = med.id
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="CV-B1", quantity=50, loose_units=0,
                                 initial_quantity=50, purchase_price=100,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "0"
            else:
                db.add(SystemSetting(key="tax_rate", value="0"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _insured_sale(self, name):
        """One insured invoice of 200.00; the company pays 80% = 160.00."""
        co = self.c.post("/api/insurance/companies", headers=self.h, json={"name_en": name, "default_coverage_pct": 80})
        self.assertEqual(co.status_code, 200, co.text)
        company_id = co.json()["id"]
        phone = "0120" + str(abs(hash(name)) % 10_000_000).zfill(7)  # one customer per company, one phone each
        cu = self.c.post("/api/customers", headers=self.h, json={"name_en": f"C-{name}", "phone": phone, "address": "12 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        pol = self.c.post(f"/api/customers/{cu.json()['id']}/policies", headers=self.h,
                          json={"company_id": company_id, "member_no": "M-1", "coverage_pct": 80})
        self.assertEqual(pol.status_code, 200, pol.text)
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": cu.json()["id"], "payment_method": "cash", "amount_paid": 40,
            "insurance_policy_id": pol.json()["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        body = sale.json()
        sale = body.get("sale", body)
        self.assertAlmostEqual(float(sale["total_amount"]), 200.00, places=2)
        self.assertAlmostEqual(float(sale["insurance"]["company_share"]), 160.00, places=2)
        return company_id

    def _settle(self, company_id, amount, method="cheque", reference="CHQ-77"):
        r = self.c.post(f"/api/insurance/companies/{company_id}/settlements", headers=self.h,
                        json={"amount": amount, "method": method, "reference": reference})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _statement(self, company_id):
        r = self.c.get(f"/api/insurance/companies/{company_id}/statement", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _tb(self):
        today = clock.today()
        r = self.c.get(f"/api/ledger/trial-balance?date_from={today.strftime('%Y-%m-01')}&date_to={today.isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return {row["code"]: row["balance"] for row in r.json()["accounts"]}

    def test_a_bounced_cheque_puts_the_money_back_on_the_claim_and_out_of_the_bank(self):
        company = self._insured_sale("BounceCo")
        # the seeded books already carry figures of their own, so every assertion is the move this settlement makes
        base = self._tb()
        st = self._settle(company, 100.00)
        tb = self._tb()
        self.assertAlmostEqual(tb["1010"] - base["1010"], 100.00, places=2, msg="the bank carries money that has not cleared yet")
        self.assertAlmostEqual(tb["1110"] - base["1110"], -100.00, places=2, msg="the claim drops by what arrived: 60.00 left")

        r = self.c.post(f"/api/insurance/companies/{company}/settlements/{st['id']}/void", headers=self.h,
                        json={"reason": "شيك CHQ-77 رجع من البنك"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["void_reason"], "شيك CHQ-77 رجع من البنك")
        self.assertIsNotNone(r.json()["voided_at"])

        tb = self._tb()
        self.assertAlmostEqual(tb["1010"] - base["1010"], 0.00, places=2, msg="the bank no longer holds money the shop never received")
        self.assertAlmostEqual(tb["1110"] - base["1110"], 0.00, places=2, msg="the whole claim is owed again: the reversal undoes the settlement exactly")
        line = self._statement(company)["lines"][0]
        self.assertAlmostEqual(float(line["settled"]), 0.00, places=2)
        self.assertAlmostEqual(float(line["outstanding"]), 160.00, places=2)

        # and the next settlement can collect the full 160.00, not the 60.00 that was left behind
        again = self._settle(company, 160.00, method="bank", reference="TRX-2")
        self.assertAlmostEqual(float(again["allocations"][0]["amount"]), 160.00, places=2)

    def test_the_reversal_keeps_who_did_it_and_why(self):
        company = self._insured_sale("AuditCo")
        st = self._settle(company, 50.00)
        r = self.c.post(f"/api/insurance/companies/{company}/settlements/{st['id']}/void", headers=self.h,
                        json={"reason": "recalled transfer"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "CLAIM_SETTLEMENT_VOIDED").order_by(AuditLog.id.desc()).first()
            self.assertIsNotNone(row, "a reversal is audited like a period reopen")
            self.assertIn("recalled transfer", row.details)
            self.assertIn("50.00", row.details)
            self.assertIsNotNone(row.user_id)
            kept = db.query(ClaimSettlement).filter(ClaimSettlement.id == st["id"]).first()
            self.assertIsNotNone(kept, "the row is marked, never deleted")
            self.assertEqual(kept.void_reason, "recalled transfer")
        finally:
            db.close()

    def test_a_reversal_needs_a_reason(self):
        company = self._insured_sale("ReasonCo")
        st = self._settle(company, 20.00)
        for body in ({"reason": ""}, {"reason": "   "}, {}):
            r = self.c.post(f"/api/insurance/companies/{company}/settlements/{st['id']}/void", headers=self.h, json=body)
            self.assertEqual(r.status_code, 400, (body, r.text))
            self.assertEqual(r.json()["code"], "void_reason_required")
        self.assertAlmostEqual(float(self._statement(company)["lines"][0]["settled"]), 20.00, places=2,
                               msg="a refused reversal moves nothing")

    def test_a_settlement_is_reversed_once(self):
        company = self._insured_sale("OnceCo")
        st = self._settle(company, 30.00)
        first = self.c.post(f"/api/insurance/companies/{company}/settlements/{st['id']}/void", headers=self.h,
                            json={"reason": "bounced"})
        self.assertEqual(first.status_code, 200, first.text)
        second = self.c.post(f"/api/insurance/companies/{company}/settlements/{st['id']}/void", headers=self.h,
                             json={"reason": "bounced"})
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(second.json()["code"], "settlement_already_voided")

    def test_a_settlement_of_another_company_is_not_found(self):
        company = self._insured_sale("OwnerCo")
        other = self.c.post("/api/insurance/companies", headers=self.h, json={"name_en": "OtherCo", "default_coverage_pct": 0})
        st = self._settle(company, 10.00)
        r = self.c.post(f"/api/insurance/companies/{other.json()['id']}/settlements/{st['id']}/void", headers=self.h,
                        json={"reason": "wrong company"})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "settlement_not_found")

    def test_a_closed_month_is_not_rewritten(self):
        company = self._insured_sale("ClosedCo")
        st = self._settle(company, 40.00)
        month = (clock.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        db = SessionLocal()
        try:
            db.add(AccountingPeriodClose(month=month, note="closed for the test"))
            db.commit()
            row = db.get(ClaimSettlement, st["id"])
            row.created_at = clock.now() - timedelta(days=40)  # dated in the month that is now closed
            db.commit()
        finally:
            db.close()
        r = self.c.post(f"/api/insurance/companies/{company}/settlements/{st['id']}/void", headers=self.h,
                        json={"reason": "bounced"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        db = SessionLocal()
        try:
            self.assertIsNone(db.get(ClaimSettlement, st["id"]).voided_at, "a refused reversal marks nothing")
            db.query(AccountingPeriodClose).delete()
            db.commit()
        finally:
            db.close()
