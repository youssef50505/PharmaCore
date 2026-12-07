"""The rate a sale is charged at, one test per branch of the rule (#2210, #2281).

1. The field is left out: the shop's rate applies, and the sale is recorded at that rate, not at nothing.
2. The field states the shop's rate: accepted, same numbers.
3. The field states a rate the shop does not charge: refused, and the refusal names both rates.
4. A shop with no rate: leaving the field out records no rate at all, and a stated zero records a zero.

The numbers are written by hand: one 100.00 line on a 14% shop is 114.00, of which 14.00 is tax.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_taxcontract_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'taxcontract.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, SystemSetting, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SaleTaxRateContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="till", full_name_en="t", full_name_ar="t", password_hash=sec.hash_password("pw12345678"),
                        role="assistant", branch_id=1, salary=1.0, is_active=True))
            med = Medicine(name_en="Contract Med", name_ar="دواء", barcode="CTR-1", purchase_price=5.0,
                           selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="C", quantity=500, purchase_price=5.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for u, p in (("admin", "admin123"), ("till", "pw12345678")):
            token = cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]
            cls.h[u] = {"Authorization": f"Bearer {token}"}
        opened = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def set_rate(self, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = str(rate)
            else:
                db.add(SystemSetting(key="tax_rate", value=str(rate)))
            db.commit()
        finally:
            db.close()

    def sale(self, **over):
        body = {"branch_id": 1, "items": [{"medicine_id": self.med, "quantity": 1}],
                "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        return self.c.post("/api/sales", headers=self.h["till"], json=body)

    def stored_rate(self, sale_id):
        """The rate the sale's lines were recorded with (SaleItem.tax_rate_pct), one line per sale here."""
        db = SessionLocal()
        try:
            line = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one()
            return line.tax_rate_pct
        finally:
            db.close()

    def sales_count(self):
        db = SessionLocal()
        try:
            return db.query(Sale).count()
        finally:
            db.close()

    def test_1_leaving_the_field_out_charges_and_records_the_shop_rate(self):
        self.set_rate(14)
        r = self.sale()
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertAlmostEqual(body["total_amount"], 114.00, places=2)
        self.assertAlmostEqual(body["tax_amount"], 14.00, places=2)
        self.assertEqual(Decimal(str(self.stored_rate(body["id"]))), Decimal("14"))

    def test_2_stating_the_shop_rate_is_accepted_with_the_same_numbers(self):
        self.set_rate(14)
        r = self.sale(tax_rate=14)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertAlmostEqual(body["total_amount"], 114.00, places=2)
        self.assertAlmostEqual(body["tax_amount"], 14.00, places=2)
        self.assertEqual(Decimal(str(self.stored_rate(body["id"]))), Decimal("14"))

    def test_3_a_rate_the_shop_does_not_charge_is_refused_and_names_both(self):
        self.set_rate(14)
        before = self.sales_count()
        for stated in (0, 5):
            r = self.sale(tax_rate=stated)
            self.assertEqual(r.status_code, 422, r.text)
            body = r.json()
            self.assertEqual(body["code"], "tax_rate_missing")
            self.assertIn("14%", body["detail"], body["detail"])
            self.assertIn(f"{stated}%", body["detail"], body["detail"])
        self.assertEqual(self.sales_count(), before, "a refused sale may not be recorded")

    def test_3b_the_refusal_is_the_sentence_the_cashier_reads_in_arabic(self):
        # The till sends Accept-Language: ar on every request (frontend/src/shared/api/api.ts), so what the cashier
        # reads at the counter is detail_ar, not detail. The words matter: the sentence has to say both rates and what
        # to do next, because the screen shows nothing else about the refusal and the cashier cannot look up a code.
        self.set_rate(14)
        before = self.sales_count()
        r = self.c.post("/api/sales", headers={**self.h["till"], "Accept-Language": "ar"},
                        json={"branch_id": 1, "items": [{"medicine_id": self.med, "quantity": 1}],
                              "payment_method": "cash", "amount_paid": 100000, "tax_rate": 0})
        self.assertEqual(r.status_code, 422, r.text)
        body = r.json()
        self.assertEqual(body["code"], "tax_rate_missing")
        self.assertEqual(
            body["detail"],
            "المحل بيحسب ضريبة 14% والفاتورة جاية بنسبة 0%. سيب النسبة فاضية عشان تتحسب نسبة المحل.",
        )
        self.assertEqual(self.sales_count(), before, "a refused sale may not be recorded")

    def test_5_the_owner_may_give_a_shop_with_no_rate_one(self):
        # A shop with no rate has to be given one by someone, and that is the owner's call: the rate is stored on the
        # line, and the sale is charged it.
        self.set_rate(0)
        r = self.c.post("/api/sales", headers=self.h["admin"],
                        json={"branch_id": 1, "items": [{"medicine_id": self.med, "quantity": 1}],
                              "payment_method": "cash", "amount_paid": 100000, "tax_rate": 14})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertAlmostEqual(body["total_amount"], 114.00, places=2)
        self.assertAlmostEqual(body["tax_amount"], 14.00, places=2)
        self.assertEqual(Decimal(str(self.stored_rate(body["id"]))), Decimal("14"))

    def test_6_the_till_may_not_give_a_shop_with_no_rate_one(self):
        # The same body from a cashier: the shop's rate is the owner's setting, and the till cannot invent one.
        self.set_rate(0)
        before = self.sales_count()
        r = self.sale(tax_rate=14)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "tax_rate_forbidden")
        self.assertEqual(self.sales_count(), before, "a refused sale may not be recorded")

    def test_4_a_shop_with_no_rate_records_no_rate_and_a_stated_zero_records_zero(self):
        self.set_rate(0)
        silent = self.sale()
        self.assertEqual(silent.status_code, 200, silent.text)
        self.assertAlmostEqual(silent.json()["total_amount"], 100.00, places=2)
        self.assertIsNone(self.stored_rate(silent.json()["id"]))

        zero = self.sale(tax_rate=0)
        self.assertEqual(zero.status_code, 200, zero.text)
        self.assertAlmostEqual(zero.json()["total_amount"], 100.00, places=2)
        self.assertEqual(Decimal(str(self.stored_rate(zero.json()["id"]))), Decimal("0"))


if __name__ == "__main__":
    unittest.main()
