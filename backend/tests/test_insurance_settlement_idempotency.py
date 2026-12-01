"""Insurance company settlements are money-moving POSTs, so they take an Idempotency-Key like every other money POST.

Cases TC-INS-IDEM-01..05. A retried "record the transfer" must never book the same money twice; a rejected one
must stay retryable with the same key once the amount is fixed. Reproduction on main (de420f6): two identical
POSTs with the same Idempotency-Key recorded 2 settlements, both 200, no Idempotent-Replayed header - because
app/core/idempotency.py PATHS does not list insurance/companies/{id}/settlements.
"""
import os
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_idem_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins_idem.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ClaimSettlement, Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InsuranceSettlementIdempotencyTests(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def insured_company(self, qty=2):
        """A company with one insured invoice; returns (company_id, amount the company owes)."""
        type(self).n += 1
        n = self.n
        co = self.c.post("/api/insurance/companies", headers=self.h,
                         json={"name_en": f"Idem Co {n}", "default_coverage_pct": 100})
        self.assertEqual(co.status_code, 200, co.text)
        co = co.json()["id"]
        cu = self.c.post("/api/customers", headers=self.h,
                         json={"name_en": f"Idem Cust {n}", "phone": f"0160000{n:04d}", "address": "12 Nile Street"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cu}/policies", headers=self.h, json={"company_id": co}).json()["id"]
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 100000,
            "insurance_policy_id": pol, "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        return co, Decimal(str(sale.json()["insurance"]["company_share"]))

    def settle(self, co, amount, key=None, method="bank"):
        h = dict(self.h)
        if key:
            h["Idempotency-Key"] = key
        return self.c.post(f"/api/insurance/companies/{co}/settlements", headers=h,
                           json={"amount": float(amount), "method": method})

    def settlements_of(self, co):
        db = SessionLocal()
        try:
            return db.query(ClaimSettlement).filter(ClaimSettlement.company_id == co).all()
        finally:
            db.close()

    def statement(self, co):
        r = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_tc_ins_idem_01_replay_of_the_same_request_books_the_money_once(self):
        """TC-INS-IDEM-01: a retry with the same key and body returns the first answer and books nothing new."""
        co, owed = self.insured_company()
        first = self.settle(co, 10, key=f"settle-{co}-01")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertNotIn("idempotent-replayed", {k.lower() for k in first.headers})

        again = self.settle(co, 10, key=f"settle-{co}-01")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json(), first.json(), "the replayed body must be identical to the first answer")
        self.assertEqual(again.headers.get("idempotent-replayed"), "true")
        self.assertEqual(len(self.settlements_of(co)), 1, "the retry must not record a second settlement")
        self.assertEqual(Decimal(str(self.statement(co)["totals"]["settled"])), Decimal("10"))
        self.assertEqual(Decimal(str(self.statement(co)["totals"]["outstanding"])), owed - Decimal("10"))

    def test_tc_ins_idem_02_same_key_with_a_different_amount_is_refused(self):
        """TC-INS-IDEM-02: reusing a key for a different body is a 422, and the first settlement stands alone."""
        co, _ = self.insured_company()
        self.assertEqual(self.settle(co, 5, key=f"settle-{co}-02").status_code, 200)
        clash = self.settle(co, 7, key=f"settle-{co}-02")
        self.assertEqual(clash.status_code, 422, clash.text)
        self.assertEqual(clash.json()["code"], "idempotency_key_reused")
        self.assertEqual(len(self.settlements_of(co)), 1)
        self.assertEqual(Decimal(str(self.statement(co)["totals"]["settled"])), Decimal("5"))

    def test_tc_ins_idem_03_without_a_key_two_payments_are_two_payments(self):
        """TC-INS-IDEM-03: the header stays optional, so older clients keep recording separate transfers."""
        co, _ = self.insured_company()
        self.assertEqual(self.settle(co, 3).status_code, 200)
        self.assertEqual(self.settle(co, 3).status_code, 200)
        self.assertEqual(len(self.settlements_of(co)), 2)
        self.assertEqual(Decimal(str(self.statement(co)["totals"]["settled"])), Decimal("6"))

    def test_tc_ins_idem_04_concurrent_retries_of_one_transfer_book_it_once(self):
        """TC-INS-IDEM-04: five parallel posts of one key record one settlement; the rest replay or are told it is running."""
        co, _ = self.insured_company(qty=4)
        key = f"settle-{co}-04"
        codes = []

        def go():
            codes.append(TestClient(app).post(f"/api/insurance/companies/{co}/settlements",
                                              headers={**self.h, "Idempotency-Key": key},
                                              json={"amount": 4.0, "method": "bank"}).status_code)

        threads = [threading.Thread(target=go) for _ in range(5)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(codes.count(200) + codes.count(409), 5, codes)
        self.assertEqual(set(codes) - {200, 409}, set(), codes)
        self.assertEqual(len(self.settlements_of(co)), 1, codes)
        self.assertEqual(Decimal(str(self.statement(co)["totals"]["settled"])), Decimal("4"))

    def test_tc_ins_idem_05_a_refused_amount_does_not_burn_the_key(self):
        """TC-INS-IDEM-05: a rejected settlement is not stored, so the same key works once the amount is correct."""
        co, owed = self.insured_company()
        key = f"settle-{co}-05"
        too_much = self.settle(co, owed + 1, key=key)
        self.assertEqual(too_much.status_code, 400, too_much.text)
        self.assertEqual(too_much.json()["code"], "settlement_exceeds_outstanding")
        self.assertEqual(len(self.settlements_of(co)), 0)

        fixed = self.settle(co, owed, key=key)
        self.assertEqual(fixed.status_code, 200, fixed.text)
        self.assertNotEqual(fixed.headers.get("idempotent-replayed"), "true", "a corrected retry must run, not replay")
        self.assertEqual(len(self.settlements_of(co)), 1)
        self.assertEqual(Decimal(str(self.statement(co)["totals"]["outstanding"])), Decimal("0"))


if __name__ == "__main__":
    unittest.main()
