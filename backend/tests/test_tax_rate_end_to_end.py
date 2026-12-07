"""The VAT rate, from the API to the paper (#2076).

`test_demo_tax_coverage` proves the seed carries the right data. That is not the same as proving the rate reaches a
customer: a mixed invoice has to add up to the piastre on the sale row, on the receipt the customer takes away, and
the rate in force on the day has to be the rate that invoice keeps forever.

Two things are pinned here:
  1. an invoice with a 14% line, an exempt line and a zero-rated line totals base + tax exactly, and the PDF the
     customer gets carries the same three numbers;
  2. changing the rate in the settings changes the next invoice and leaves the one already issued alone - its line
     keeps the rate it was sold at, and the period's VAT book does not move.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_taxe2e_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'taxe2e.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["PHARMACORE_DEMO_TAX_RATE"] = "14"  # this file is about tax: it depends on the real rate
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem  # noqa: E402
from app.modules.analytics.vat_book import period_totals, vat_book  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _med(db, name, price, treatment, reason):
    m = Medicine(name_en=name, name_ar=name, barcode=f"TX-{name}", purchase_price=price / 2, selling_price=price,
                 min_stock=0, tax_treatment=treatment, tax_reason_code=reason)
    db.add(m)
    db.flush()
    b = MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"B-{name}", quantity=500, purchase_price=price / 2,
                      expiry_date=clock.today() + timedelta(days=400), status="active")
    db.add(b)
    db.flush()
    return m


class TaxRateEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.shop = _med(db, "TXSHOP", 100.0, "shop", "shop_default").id
            cls.exempt = _med(db, "TXEXEMPT", 50.0, "exempt", "vat_exempt_medicine").id
            cls.zero = _med(db, "TXZERO", 40.0, "zero", "zero_rated_export").id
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

    def setUp(self):
        # each test starts at the rate the seed shipped, so the tests do not depend on the order pytest runs them in
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"tax_rate": "14"}})
        self.assertEqual(r.status_code, 200, r.text)

    def mixed_sale(self):
        """One 14% line, one exempt line, one zero-rated line: 190.00 net, 14.00 VAT, 204.00 total."""
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1,
            "items": [
                {"medicine_id": self.shop, "quantity": 1},
                {"medicine_id": self.exempt, "quantity": 1},
                {"medicine_id": self.zero, "quantity": 1},
            ],
            "payment_method": "cash",
            "amount_paid": 100000,
        })

    def test_the_mixed_invoice_adds_up_to_the_piastre(self):
        r = self.mixed_sale()
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(round(sale["total_amount"], 2), 204.00)
        self.assertEqual(round(sale["tax_amount"], 2), 14.00)

        db = SessionLocal()
        try:
            rows = db.query(SaleItem).filter_by(sale_id=sale["id"]).order_by(SaleItem.id).all()
            got = [(i.tax_treatment, round(float(i.tax_rate_pct or 0), 2), round(float(i.tax_amount or 0), 2)) for i in rows]
        finally:
            db.close()
        # the line stores the rate it was actually charged: 14 on the taxable line, 0 on the exempt and the
        # zero-rated ones - the treatment is what the VAT book reads, the rate is what the customer paid.
        self.assertEqual(got, [("shop", 14.0, 14.0), ("exempt", 0.0, 0.0), ("zero", 0.0, 0.0)])

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is not installed in this image")
    def test_the_receipt_carries_the_same_numbers(self):
        sale = self.mixed_sale().json()
        r = self.c.get(f"/api/sales/{sale['id']}/receipt/pdf", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertEqual(r.headers["content-type"], "application/pdf")
        pdf = TMP / f"receipt-{sale['id']}.pdf"
        pdf.write_bytes(r.content)
        text = subprocess.run(["pdftotext", "-layout", str(pdf), "-"], capture_output=True, text=True).stdout
        self.assertIn("204.00", text)  # the total the customer pays
        self.assertIn("14.00", text)  # the VAT inside it
        self.assertIn("190.00", text)  # and the net it was charged on

    def vat_today(self):
        db = SessionLocal()
        try:
            lo = datetime.combine(clock.today(), datetime.min.time())
            return float(period_totals(vat_book(db, lo, lo + timedelta(days=1)))["vat"])
        finally:
            db.close()

    def test_a_new_rate_changes_the_next_invoice_and_not_the_last_one(self):
        before = self.vat_today()
        first = self.mixed_sale().json()
        self.assertEqual(round(first["tax_amount"], 2), 14.00)

        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"tax_rate": "10"}})
        self.assertEqual(r.status_code, 200, r.text)
        current = self.c.get("/api/settings", headers=self.h).json()
        current = current.get("settings", current)
        self.assertEqual(current["tax_rate"], "10")

        second = self.mixed_sale().json()
        self.assertEqual(round(second["tax_amount"], 2), 10.00, "the new invoice charges the rate in force now")
        self.assertEqual(round(second["total_amount"], 2), 200.00)

        db = SessionLocal()
        try:
            old = db.query(Sale).filter_by(id=first["id"]).one()
            self.assertEqual(round(float(old.tax_amount), 2), 14.00, "an issued invoice keeps the rate it was sold at")
            self.assertEqual(round(float(old.total_amount), 2), 204.00)
            old_line = db.query(SaleItem).filter_by(sale_id=first["id"]).order_by(SaleItem.id).first()
            self.assertEqual(round(float(old_line.tax_rate_pct), 2), 14.0)
        finally:
            db.close()

        # the book is the whole day, and the demo seed already sold today: the two invoices have to add 14 + 10 to it
        self.assertEqual(round(self.vat_today() - before, 2), 24.00, "the book reads the lines, not today's rate")
