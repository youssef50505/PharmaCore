"""A basket can mix a taxed line and an exempt one, and only the taxed line carries VAT.

Egyptian VAT is per item, and the e-invoice declares it per line: a pharmacy that sells an exempt medicine next to
a 14% one on the same bill could not say so. The sale took one rate for the whole invoice, and a line could not be
marked exempt, so the exempt medicine was charged 14% on the paper and in the books, and the e-invoice declared a
taxable amount for a supply that carries none.

Hand-computed case: two lines at 100.00, one taxable at 14% and one exempt -> 14.00 of VAT and 214.00 to pay.
"""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exemptline_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'exempt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleReturn, SystemSetting  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExemptLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.taxed = cls._medicine(db, "Taxed Med", "دواء خاضع", "EX-TAX", "EG-100001-01")
            cls.exempt = cls._medicine(db, "Plain Med", "دواء معفى", "EX-EXM", "EG-100001-02")
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        # the e-invoice builder refuses a payload until the pharmacy's ETA identity is complete
        cls.c.put("/api/settings", headers=cls.h, json={"settings": {
            "eta_rin": "123456789", "tax_number": "123456789", "eta_pos_serial": "POS-1", "eta_branch_code": "0",
            "eta_branch_governorate": "IS", "eta_branch_region_city": "Ismailia", "eta_branch_building": "1",
            "eta_branch_street": "Test street", "eta_activity_code": "477301"}})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @staticmethod
    def _medicine(db, en, ar, barcode, egs):
        med = Medicine(name_en=en, name_ar=ar, barcode=barcode, purchase_price=60.0, selling_price=100.0,
                       min_stock=0, egs_tax_code=egs)
        db.add(med)
        db.flush()
        db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"B-{barcode}", quantity=50,
                             purchase_price=60.0, selling_price=100.0,
                             expiry_date=clock.today() + timedelta(days=300), status="active"))
        return med.id

    def mixed_basket(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.taxed, "quantity": 1},
                      {"medicine_id": self.exempt, "quantity": 1, "tax_exempt": True}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def vat_balance(self):
        today = clock.today()
        with SessionLocal() as db:
            tb = ledger.trial_balance(ledger.journal(db, today, today))
        return Decimal(str(next((a["balance"] for a in tb["accounts"] if a["code"] == "2100"), 0)))

    def test_a_mixed_basket_charges_vat_only_on_the_taxable_line(self):
        before = self.vat_balance()
        sale = self.mixed_basket()
        # hand-computed: 200.00 of goods, 14% on the 100.00 taxable line only -> 14.00 VAT, 214.00 total
        self.assertAlmostEqual(sale["subtotal"], 200.00, places=2)
        self.assertAlmostEqual(sale["tax_amount"], 14.00, places=2)
        self.assertAlmostEqual(sale["total_amount"], 214.00, places=2)
        lines = {it["medicine_id"]: it for it in sale["items"]}
        self.assertTrue(lines[self.exempt]["tax_exempt"], lines[self.exempt])
        self.assertFalse(lines[self.taxed]["tax_exempt"], lines[self.taxed])
        self.assertAlmostEqual(lines[self.taxed]["tax_amount"], 14.00, places=2)
        self.assertAlmostEqual(lines[self.exempt]["tax_amount"], 0.00, places=2)
        # the books carry the same 14.00: a credit on the VAT account, not 28.00
        self.assertAlmostEqual(float(before - self.vat_balance()), 14.00, places=2)

    def test_the_receipt_shows_the_exempt_line_and_the_tax_on_the_other(self):
        sale = self.mixed_basket()
        r = self.c.get(f"/api/sales/{sale['id']}/receipt/pdf", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        pdf = TMP / "mixed.pdf"
        pdf.write_bytes(r.content)
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
        self.assertIn("Tax", text)
        self.assertIn("14.00", text)
        self.assertIn("214.00", text)
        self.assertIn("(exempt)", text.lower())

    def test_the_e_invoice_declares_each_line_with_its_own_tax(self):
        sale = self.mixed_basket()
        r = self.c.get(f"/api/einvoice/sales/{sale['id']}/payload", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["ready"], body.get("problems"))
        doc = body["payload"]
        self.assertAlmostEqual(float(doc["netAmount"]), 200.00, places=2)
        self.assertAlmostEqual(float(doc["totalAmount"]), 214.00, places=2)
        self.assertAlmostEqual(float(doc["taxTotals"][0]["amount"]), 14.00, places=2)
        lines = {i["itemCode"]: i for i in doc["itemData"]}
        taxed, exempt = lines["EG-100001-01"], lines["EG-100001-02"]
        self.assertAlmostEqual(float(taxed["netSale"]), 100.00, places=2)
        self.assertAlmostEqual(float(taxed["total"]), 114.00, places=2)
        self.assertAlmostEqual(float(taxed["taxableItems"][0]["amount"]), 14.00, places=2)
        self.assertAlmostEqual(float(taxed["taxableItems"][0]["rate"]), 14.00, places=2)
        self.assertAlmostEqual(float(exempt["netSale"]), 100.00, places=2)
        self.assertAlmostEqual(float(exempt["total"]), 100.00, places=2)
        self.assertNotIn("taxableItems", exempt, exempt)

    def test_returning_the_exempt_line_gives_back_no_vat(self):
        sale = self.mixed_basket()
        exempt_item = next(it for it in sale["items"] if it["medicine_id"] == self.exempt)
        before = self.vat_balance()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": exempt_item["id"], "quantity": 1}], "reason": "مرتجع"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        # the exempt line carried no VAT, so nothing comes back to the VAT account
        self.assertAlmostEqual(body["refund_amount"], 100.00, places=2)
        self.assertAlmostEqual(body["tax_amount"], 0.00, places=2)
        self.assertAlmostEqual(body["net_amount"], 100.00, places=2)
        self.assertAlmostEqual(float(before - self.vat_balance()), 0.00, places=2)

    def test_returning_the_taxed_line_gives_back_its_14(self):
        sale = self.mixed_basket()
        taxed_item = next(it for it in sale["items"] if it["medicine_id"] == self.taxed)
        before = self.vat_balance()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": taxed_item["id"], "quantity": 1}], "reason": "مرتجع"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertAlmostEqual(body["refund_amount"], 114.00, places=2)
        self.assertAlmostEqual(body["tax_amount"], 14.00, places=2)
        self.assertAlmostEqual(body["net_amount"], 100.00, places=2)
        self.assertAlmostEqual(float(self.vat_balance() - before), 14.00, places=2)

    def test_a_fully_taxable_basket_is_unchanged(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.taxed, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertAlmostEqual(sale["tax_amount"], 28.00, places=2)
        self.assertAlmostEqual(sale["total_amount"], 228.00, places=2)


if __name__ == "__main__":
    unittest.main()
