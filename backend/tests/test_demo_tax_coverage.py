"""The demo data has to touch the VAT path (#2076).

A demo where every medicine follows a shop rate of 0% teaches nothing: the till, the receipt and the VAT book never
compute a tax, so a defect in any of them looks like a clean run. That is how #2076 stayed invisible - 15,300.95 of
sales and 0.00 of tax. This is the data side: the shop charges the real 14%, the catalogue carries all three
treatments, one invoice mixes them, a received order carries input VAT, and a sale written through the API stores
the tax it charged on its own line.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_demotax_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tax.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["PHARMACORE_DEMO_TAX_RATE"] = "14"  # this file is the one that depends on the real rate
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, PurchaseOrder, Sale, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.analytics.vat_book import period_totals, vat_book  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DemoTaxCoverageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["PHARMACORE_DEMO_DATA"] = "1"
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
            cls.shop_id = db.query(Medicine).filter(Medicine.tax_treatment == "shop", Medicine.requires_prescription == False).first().id  # noqa: E712
            cls.exempt_id = db.query(Medicine).filter(Medicine.tax_treatment == "exempt").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_shop_charges_the_real_vat_rate(self):
        with SessionLocal() as db:
            self.assertEqual(db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").one().value, "14")

    def test_the_catalogue_covers_all_three_treatments(self):
        with SessionLocal() as db:
            counts = {t: db.query(Medicine).filter(Medicine.tax_treatment == t).count() for t in ("shop", "exempt", "zero")}
        self.assertGreaterEqual(counts["shop"], 10, counts)
        self.assertGreaterEqual(counts["exempt"], 2, counts)
        self.assertGreaterEqual(counts["zero"], 1, counts)

    def test_a_sale_stores_the_tax_it_charged_on_each_line(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1,
            "items": [{"medicine_id": self.shop_id, "quantity": 1}, {"medicine_id": self.exempt_id, "quantity": 1}],
            "payment_method": "cash", "amount_paid": 100000,
        })
        self.assertEqual(r.status_code, 200, r.text)
        sale_id = r.json()["id"]
        with SessionLocal() as db:
            sale = db.get(Sale, sale_id)
            lines = {line.medicine_id: line for line in db.query(SaleItem).filter(SaleItem.sale_id == sale_id).all()}
            shop, exempt = lines[self.shop_id], lines[self.exempt_id]
            self.assertEqual(shop.tax_treatment, "shop")
            self.assertEqual(exempt.tax_treatment, "exempt")
            self.assertGreater(float(shop.tax_amount or 0), 0, "the taxable line was sold with no VAT on it")
            self.assertEqual(float(exempt.tax_amount or 0), 0.0)
            self.assertEqual(float(shop.tax_rate_pct), 14.0)
            self.assertAlmostEqual(float(shop.tax_amount), round(float(shop.line_total) * 0.14, 2), places=2)
            self.assertAlmostEqual(float(sale.tax_amount or 0), float(shop.tax_amount), places=2)

    def test_one_historical_invoice_mixes_a_taxable_and_an_exempt_line(self):
        with SessionLocal() as db:
            mixed = []
            for sale in db.query(Sale).all():
                treatments = {line.tax_treatment for line in sale.items}
                if {"shop", "exempt"} <= treatments:
                    mixed.append(sale.invoice_number)
        self.assertTrue(mixed, "no invoice in the demo sells a taxable and an exempt line together")

    def test_the_received_order_carries_input_vat(self):
        with SessionLocal() as db:
            po = db.query(PurchaseOrder).filter(PurchaseOrder.status == "received").first()
            self.assertIsNotNone(po)
            self.assertGreater(float(po.tax_amount or 0), 0, "the received order carries no input VAT")

    def test_the_vat_book_splits_taxable_and_exempt_turnover(self):
        with SessionLocal() as db:
            lo, hi = date.today() - timedelta(days=30), date.today() + timedelta(days=1)
            book = period_totals(vat_book(db, lo, hi))
        self.assertGreater(float(book["turnover"]["shop"]), 0, book)
        self.assertGreater(float(book["turnover"]["exempt"]), 0, book)
        self.assertGreater(float(book["vat"]), 0, book)


if __name__ == "__main__":
    unittest.main()
