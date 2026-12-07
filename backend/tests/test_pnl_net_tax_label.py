"""The profit report calls its tax figure "net tax", the VAT report calls its own "tax collected".

The two reports show different numbers on purpose: the VAT report's tax collected is what the month charged
(28.00 on a 200.00 taxed bill), the profit report's figure is what is left after the tax refunded (14.00 once half
that bill came back). Both were labelled "tax collected", so a reader comparing the two documents saw two different
figures under one name and had no way to tell a definition from an error.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pnltax_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pnltax.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PnlNetTaxLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="Label Med", name_ar="دواء التسمية", barcode="PNL-1", purchase_price=60.0,
                           selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PL1", quantity=50, purchase_price=60.0,
                                 selling_price=100.0, expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        # two boxes at 100.00: 28.00 tax on the bill, then half of it back (14.00 refunded)
        sale = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "items": [{"medicine_id": cls.med, "quantity": 2}], "payment_method": "cash",
            "amount_paid": 100000}).json()
        cls.sale = sale
        ret = cls.c.post(f"/api/sales/{sale['id']}/returns", headers=cls.h,
                         json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "مرتجع"})
        assert ret.status_code == 200, ret.text
        cls.month = f"{clock.today().year:04d}-{clock.today().month:02d}"

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_profit_report_calls_the_figure_net_tax(self):
        body = self.c.get(f"/api/reports/profit-loss?month={self.month}", headers=self.h).json()
        # hand-computed: the sale charged 28.00 and the return gave 14.00 back
        self.assertAlmostEqual(body["info"]["tax_collected"], 14.00, places=2)
        for lang, words in (("en", "Net tax"), ("ar", "صافي الضريبة")):
            r = self.c.get(f"/api/reports/profit-loss/export?month={self.month}&fmt=xlsx&lang={lang}", headers=self.h)
            self.assertEqual(r.status_code, 200, r.text)
            ws = load_workbook(io.BytesIO(r.content)).worksheets[0]
            cells = [str(c.value or "") for row in ws.iter_rows() for c in row]
            self.assertTrue(any(words in c for c in cells), f"{words} not in the {lang} export: {cells[:40]}")
            self.assertFalse(any(c.strip() == "Tax collected" or c.strip() == "الضريبة المحصلة" for c in cells),
                             f"the old wording is still in the {lang} export")

    def test_the_vat_report_keeps_tax_collected_for_the_gross_figure(self):
        body = self.c.get(f"/api/reports/vat?month={self.month}", headers=self.h).json()
        # hand-computed: 28.00 charged on the month's sales, 14.00 given back, 14.00 due
        self.assertAlmostEqual(body["tax_collected"], 28.00, places=2)
        self.assertAlmostEqual(body["tax_refunded"], 14.00, places=2)
        self.assertAlmostEqual(body["net_tax_due"], 14.00, places=2)


if __name__ == "__main__":
    unittest.main()
