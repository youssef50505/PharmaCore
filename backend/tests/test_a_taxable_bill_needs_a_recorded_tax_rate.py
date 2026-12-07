"""A taxable bill cannot be issued while the shop has no tax rate recorded.

`sales_service` read the rate as `settings.get("tax_rate", "0")`, so a pharmacy that never recorded its rate sold
everything at 0% VAT without a word: the paper said 0.00, the monthly return went in at zero, and nothing in the
system ever said so. The screen refuses to save a zero, but the API still opened the door.

The rate is the owner's setting. A shop with no rate recorded refuses a bill that carries a taxable line, and says
why; an exempt line carries its own treatment and still sells, because exemption is a property of the item, not the
absence of a rate. A rate written as zero is treated as not recorded, with its own message so the two are told apart.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tax_rate_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tax.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def set_tax_rate(value):
    """`None` removes the setting: the shop has not recorded a rate at all."""
    with SessionLocal() as db:
        row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
        if value is None:
            if row:
                db.delete(row)
        elif row:
            row.value = value
        else:
            db.add(SystemSetting(key="tax_rate", value=value))
        db.commit()


def setting(key):
    with SessionLocal() as db:
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        return row.value if row else None


class TaxRateMustBeRecorded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # a non-medicine line: medicines are exempt in Egypt, so a medicine is the wrong subject for the taxable case
            taxable = Medicine(name_en="COSMETIC-LINE", name_ar="مستحضر خاضع", barcode="TAXR-01",
                               purchase_price=40, selling_price=100, min_stock=0, category="Cosmetics",
                               egs_tax_code="EG-200002-02", tax_treatment="shop", tax_reason_code="shop_default")
            exempt = Medicine(name_en="EXEMPT-LINE", name_ar="صنف معفى", barcode="TAXR-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([taxable, exempt])
            db.flush()
            for med, lot in ((taxable, "TAXR-B1"), (exempt, "TAXR-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=50,
                                     loose_units=0, initial_quantity=50, purchase_price=40,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.taxable_id, cls.exempt_id = taxable.id, exempt.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def tearDown(self):
        set_tax_rate("14")  # leave the shop with a recorded rate for the next test

    def sell(self, medicine_id, quantity=1):
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": medicine_id, "quantity": quantity}]})

    def test_a_freshly_seeded_shop_charges_the_standard_rate_not_zero(self):
        # nothing in this test touches the setting: the seed itself has to carry the standard rate, or a new pharmacy
        # starts life issuing 0% bills and nobody finds out until the return
        self.assertEqual(setting("tax_rate"), "14")
        r = self.sell(self.taxable_id)
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json().get("sale", r.json())
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2)
        self.assertAlmostEqual(float(sale["total_amount"]), 114.00, places=2)

    def test_no_rate_recorded_stores_the_line_without_a_rate(self):
        # #2281, decided on this branch's rebase: a shop with no rate recorded still sells. The line is stored with no
        # rate at all (NULL, never a 0 that reads like a decision), the bill carries no VAT, and the declaration screen
        # is what names the gap - a refusal here would stop a pharmacy that has not set the rate yet.
        set_tax_rate(None)
        r = self.sell(self.taxable_id)
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json().get("sale", r.json())
        self.assertAlmostEqual(float(sale["tax_amount"]), 0.00, places=2)
        self.assertAlmostEqual(float(sale["total_amount"]), 100.00, places=2)
        db = SessionLocal()
        try:
            line = db.query(SaleItem).filter(SaleItem.sale_id == sale["id"]).first()
            self.assertIsNone(line.tax_rate_pct, "a missing rate is stored as NULL, not as 0.000")
        finally:
            db.close()

    def test_no_rate_recorded_still_sells_an_exempt_line(self):
        set_tax_rate(None)
        r = self.sell(self.exempt_id)
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_recorded_rate_sells_the_taxable_line_and_charges_its_tax(self):
        set_tax_rate("14")
        r = self.sell(self.taxable_id)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2)
        self.assertAlmostEqual(float(sale["total_amount"]), 114.00, places=2)

    def test_a_till_that_sends_no_rate_is_charged_the_shop_rate(self):
        """0 in the body means "charge the shop's rate", not "charge nothing": a zero in the request never talks the
        shop out of its recorded rate, and a till that sends no field at all is charged the same. This used to be
        invisible because the shop's rate was 0 by default. It is pinned here rather than in the shared pos_golden
        fixture, because the till has to reproduce every number in that fixture and it has one rate for the whole
        basket, so a zero-VAT case cannot live there (#2163). Not a red-before-green fix: it is the coverage the
        deleted fixture case carried, moved to the backend where the rule lives."""
        set_tax_rate("14")
        # #2281: the field left out means "charge the shop's rate"; a stated zero is a different fact and a rated shop
        # refuses it (422), naming both rates. Before this rebase both cases were expected to sell at 14%.
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.taxable_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json().get("sale", r.json())
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2)
        self.assertAlmostEqual(float(sale["total_amount"]), 114.00, places=2)
        stated = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000, "tax_rate": 0,
            "items": [{"medicine_id": self.taxable_id, "quantity": 1}]})
        self.assertEqual(422, stated.status_code, stated.text)
        self.assertEqual("tax_rate_missing", stated.json()["code"], stated.text)

    def test_a_rate_recorded_as_zero_sells_untaxed(self):
        """A saved 0 is the owner saying the shop is not registered, and it sells at 0% VAT without a word of
        complaint. This test used to expect a 409 tax_rate_zero here; the refusal now belongs to the missing rate
        alone, because a shop under the threshold would otherwise be unable to sell anything at all until someone
        typed a rate it does not have (main agent decision, 7 Dec 2026). The blank case is the test above."""
        set_tax_rate("0")
        r = self.sell(self.taxable_id)
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json().get("sale", r.json())
        self.assertAlmostEqual(float(sale["tax_amount"]), 0.00, places=2)
        self.assertAlmostEqual(float(sale["total_amount"]), 100.00, places=2)


if __name__ == "__main__":
    unittest.main()
