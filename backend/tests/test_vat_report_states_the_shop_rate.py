"""The VAT return states the shop's own rate, so the paper can check its own figures (#2077).

The screen prints the taxable base beside the tax, and a guard compares `net_tax_due` with that base at the shop's
rate. The rate was never in the answer: main shipped the screen with a guard that could never fire, because
`Number(undefined) || 0` is zero and the comparison never ran. Measured on `fef15434`: the response carried 16 keys
and `tax_rate` was not one of them.

Hand arithmetic: one taxable box at 100.00 net carries 14.00 of VAT at 14%, so the month's taxable base grows by
100.00 and its net output tax by 14.00, and 100.00 x 14% is 14.00 - the base at the rate the paper prints beside it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatrate_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'vr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class VatReportStatesTheRate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="RATE-ITEM", name_ar="صنف خاضع", barcode="VRT-TAX-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(plain)
            db.flush()
            db.add(MedicineBatch(medicine_id=plain.id, branch_id=1, batch_number="VRT-B1", quantity=50,
                                 loose_units=0, initial_quantity=50, purchase_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            cls._set_rate(db, "14")
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @staticmethod
    def _set_rate(db, value):
        row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
        if row:
            row.value = value
        else:
            db.add(SystemSetting(key="tax_rate", value=value))

    def _rate(self, value):
        db = SessionLocal()
        try:
            self._set_rate(db, value)
            db.commit()
        finally:
            db.close()

    def _vat(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
        finally:
            db.close()

    def test_the_return_states_the_shop_rate_and_closes_on_it(self):
        """The field has to be in the answer, and the paper's own sum has to come out right on it."""
        before = self._vat()
        self.assertIn("tax_rate", before, msg=f"the screen cannot check its own figures without the rate: {before}")
        self.assertAlmostEqual(float(before["tax_rate"]), 14.0, places=2, msg="the shop's rate, as a percentage")
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000,
            "items": [{"medicine_id": self._med_id("RATE-ITEM"), "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2)
        after = self._vat()
        base = float(after["net_taxable_sales"]) - float(before["net_taxable_sales"])
        tax = float(after["net_tax_due"]) - float(before["net_tax_due"])
        self.assertAlmostEqual(base, 100.00, places=2, msg=f"the taxable base of the bill: {after}")
        self.assertAlmostEqual(tax, 14.00, places=2, msg=f"the VAT the bill collected: {after}")
        self.assertAlmostEqual(round(base * float(after["tax_rate"])) / 100, tax, places=2,
                               msg=f"the base at the rate printed beside it is not the tax printed: {after}")

    def test_a_shop_with_no_rate_answers_zero_rather_than_nothing(self):
        """The field is always there. A shop that never set a rate answers 0, which is how the screen knows to warn
        about the rate instead of silently passing the check on an undefined."""
        try:
            self._rate("0")
            v = self._vat()
            self.assertIn("tax_rate", v, msg=f"a missing rate is still an answer, never an absent field: {v}")
            self.assertAlmostEqual(float(v["tax_rate"]), 0.0, places=2)
        finally:
            self._rate("14")


if __name__ == "__main__":
    unittest.main()
