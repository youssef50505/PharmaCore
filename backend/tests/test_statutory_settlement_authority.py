"""A payment to the tax office closes the tax payable, and only that one.

`split` spreads one amount over the three payables in order (insurance, tax, employer share). That is right for a single
remittance that settles everything, and wrong for the ordinary case: the accountant goes to the tax office and pays the
income tax alone. Measured on 99f74696 with a month of payroll at 1596 insurance and 6764 tax: remitting 6764 closed
1596 of insurance and left the tax payable untouched at 6764 (#1319).

So a payment decides its own split, in one of three ways: the shares of the three offices given explicitly (they must
add up to the amount), one amount with the office it pays named, or one amount alone - which is recorded only when
exactly one office is owed and refused with what each office is owed when several are. What is never done is spreading
the money in account order: that is the defect itself (#1900).
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stat_authority_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sa.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, PayrollPayment, StatutorySettlement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

INSURANCE = "2200.00"
TAX = "6764.00"


class StatutorySettlementAuthority(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            cls.admin_id = admin.id
            db.add(PayrollPayment(month="2026-11", user_id=admin.id, amount=Decimal("30000.00"),
                                  gross_amount=Decimal("35000.00"), insurance_withheld=Decimal(INSURANCE),
                                  tax_withheld=Decimal(TAX), employer_insurance=Decimal("0.00"),
                                  payment_method="bank_transfer", paid_by=admin.id))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def setUp(self):
        """Each test starts from the same month of payroll and no remittance: these tests share one database, and a
        payment made by one would change the balance the next one asserts."""
        db = SessionLocal()
        try:
            db.query(StatutorySettlement).delete()
            db.commit()
        finally:
            db.close()

    def _dues(self):
        return {row["code"]: Decimal(str(row["outstanding"]))
                for row in self.c.get("/api/ledger/statutory-dues", headers=self.h).json()["payables"]}

    def _pay(self, amount, **extra):
        return self.c.post("/api/ledger/statutory-dues/settlements", headers=self.h,
                           json={"amount": amount, "payment_method": "bank_transfer", **extra})

    def test_paying_the_tax_alone_leaves_the_insurance_payable_where_it_was(self):
        before = self._dues()
        self.assertEqual(before["2200"], Decimal(INSURANCE))
        self.assertEqual(before["2210"], Decimal(TAX))

        r = self._pay(float(TAX), authority="tax")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()["settlement"]
        self.assertEqual(Decimal(str(body["tax"])), Decimal(TAX))
        self.assertEqual(Decimal(str(body["insurance"])), Decimal("0.00"), "insurance was not paid")

        after = self._dues()
        self.assertEqual(after["2210"], Decimal("0.00"))
        self.assertEqual(after["2200"], Decimal(INSURANCE), "the insurance payable must not move")

    def test_paying_more_than_one_office_owes_is_refused(self):
        r = self._pay(float(TAX) + 1, authority="tax")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "settlement_exceeds_balance")

    def _audited(self):
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(AuditLog.action == "STATUTORY_SETTLEMENT").count()
        finally:
            db.close()

    def _settlement_rows(self):
        db = SessionLocal()
        try:
            return db.query(StatutorySettlement).count()
        finally:
            db.close()

    def test_one_amount_over_several_offices_is_refused_with_the_split_shown(self):
        """No shares and no office, with both offices owed: the request is refused, and the answer carries what each
        office is owed so the person can split it. Nothing recorded, nothing audited, every payable where it was."""
        before = self._dues()
        audits_before, rows_before = self._audited(), self._settlement_rows()

        r = self._pay(float(TAX))
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "settlement_split_required")
        detail = r.json()["detail"]
        self.assertIn("insurance 2200.00", detail)
        self.assertIn("tax 6764.00", detail)
        self.assertEqual(self._dues(), before, "no payable moved")
        self.assertEqual(self._audited(), audits_before, "no audit entry was written by the refused request")
        self.assertEqual(self._settlement_rows(), rows_before, "no settlement row was written")

    def test_one_amount_alone_goes_to_the_only_office_that_is_owed(self):
        """The tax is paid first, so the insurance is the only payable left: an amount with no office can only be the
        insurance money, and it is recorded there instead of being refused."""
        r = self._pay(float(TAX), authority="tax")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._dues()["2210"], Decimal("0.00"))

        r = self._pay(float(INSURANCE))
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()["settlement"]
        self.assertEqual(Decimal(str(body["insurance"])), Decimal(INSURANCE))
        self.assertEqual(Decimal(str(body["tax"])), Decimal("0.00"))
        self.assertEqual(self._dues()["2200"], Decimal("0.00"))

    def test_the_shares_are_recorded_as_written_and_nothing_else_moves(self):
        """The case that started #1900: 6764.00 paid at the tax office while 2200.00 of insurance is owed. The tax
        payable goes to zero, the insurance payable stays at 2200.00, and no piaster of it is touched."""
        before = self._dues()
        self.assertEqual(before["2200"], Decimal(INSURANCE))
        self.assertEqual(before["2210"], Decimal(TAX))

        r = self._pay(float(TAX), tax_amount=float(TAX))
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()["settlement"]
        self.assertEqual(Decimal(str(body["tax"])), Decimal(TAX))
        self.assertEqual(Decimal(str(body["insurance"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(body["amount"])), Decimal(TAX))

        after = self._dues()
        self.assertEqual(after["2210"], Decimal("0.00"), "the tax payable is what the money paid")
        self.assertEqual(after["2200"], Decimal(INSURANCE), "the insurance payable must not move a piaster")

    def test_shares_that_do_not_add_up_to_the_amount_are_refused(self):
        """6000.00 of shares under a 6764.00 remittance: the difference is refused, not quietly absorbed."""
        before = self._dues()
        audits_before = self._audited()

        r = self._pay(float(TAX), tax_amount=5000.0, insurance_amount=1000.0)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "settlement_split_mismatch")
        self.assertIn("6000.00", r.json()["detail"])
        self.assertIn("6764.00", r.json()["detail"])
        self.assertEqual(self._dues(), before, "no payable moved")
        self.assertEqual(self._audited(), audits_before)

    def test_a_share_more_than_its_own_office_owes_is_refused(self):
        """The shares add up, but the tax share is more than the tax payable: the ceiling is per office, not on the total."""
        r = self._pay(8000.0, tax_amount=8000.0)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "settlement_exceeds_balance")
        self.assertIn("6764.00", r.json()["detail"])
        self.assertEqual(self._dues()["2210"], Decimal(TAX))
