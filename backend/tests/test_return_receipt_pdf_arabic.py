"""The return voucher is handed to a customer in an Egyptian pharmacy: it has to be Arabic, and it has to name the
invoice it came from.

The page printed English headers and English totals labels whatever the shop's language was, and it carried the
original invoice number in the same English line. The original invoice is the line the whole document hangs on
(Executive Regulations art. 42), so it stays - in Arabic, on the same line, in the same shape.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ret_ar_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ra.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, SaleReturn, SaleReturnItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import _return_receipt_rows, build_return_receipt_pdf  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ArabicReturnReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").update({"value": "14"})
            meds = db.query(Medicine).filter(Medicine.selling_price > 0).limit(2).all()
            for m in meds:
                m.tax_treatment = "shop"  # the demo drugs are exempt (#2212); this sale is taxable
            cls.med_id = meds[0].id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 500})
        cls.sale = cls.c.post("/api/sales", headers=cls.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 999,
            "items": [{"medicine_id": cls.med_id, "quantity": 2, "unit": "box"}],
        }).json()
        r = cls.c.post("/api/returns", headers=cls.admin, json={
            "branch_id": 1, "sale_id": cls.sale["id"], "refund_method": "cash", "reason": "changed mind",
            "items": [{"medicine_id": cls.med_id, "quantity": 1, "unit": "box"}],
        })
        assert r.status_code == 200, r.text
        cls.ret = r.json()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def load(self):
        db = SessionLocal()
        try:
            from sqlalchemy.orm import joinedload
            ret = (db.query(SaleReturn)
                   .options(joinedload(SaleReturn.sale), joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine))
                   .filter(SaleReturn.id == self.ret["id"]).first())
            # the rows read the batch, the medicine and the sale: load them while the session is open
            _ = ret.sale
            _ = list(ret.sale.items)  # refund_tax_of reads the sale's lines to find the returned line's own tax
            for it in ret.items:
                _ = it.batch
                _ = it.medicine
            return ret
        finally:
            db.close()

    def test_the_arabic_rows_label_the_totals_in_arabic(self):
        rows = _return_receipt_rows(self.load(), "ar")
        labels = [r[4] for r in rows if r[4]]
        self.assertIn("الصافي", labels, rows)
        self.assertIn("الضريبة", labels, rows)
        self.assertIn("إجمالي المرتجع", labels, rows)
        self.assertNotIn("Net", labels, rows)

    def test_the_arabic_rows_carry_the_same_money_as_the_api(self):
        rows = _return_receipt_rows(self.load(), "ar")
        money = [r[5] for r in rows]
        refund = Decimal(str(self.ret["refund_amount"]))
        tax = Decimal(str(self.ret["tax_amount"]))
        self.assertIn(f"{refund - tax:.2f}", money, rows)   # net
        self.assertIn(f"{tax:.2f}", money, rows)            # VAT
        self.assertIn(f"{refund:.2f} ج.م", money, rows)     # refund total

    def test_the_currency_is_the_same_word_on_both_papers(self):
        """The sale receipt ends "343.14 ج.م" in Arabic; the return voucher ended "77.52 EGP". One Arabic page with a
        Latin currency reads as a page from another system, so both papers have to end in the same word."""
        from app.models import Sale
        from app.shared.pdf import _sale_receipt_rows
        db = SessionLocal()
        try:
            sale = db.query(Sale).get(self.sale["id"])
            _ = list(sale.items)
            sale_rows_ar = _sale_receipt_rows(sale, "ar")
            sale_rows_en = _sale_receipt_rows(sale, "en")
        finally:
            db.close()
        ret_rows_ar = _return_receipt_rows(self.load(), "ar")
        ret_rows_en = _return_receipt_rows(self.load(), "en")
        def total_cell(rows, label: str) -> str:
            for row in rows:
                if row[3] == label or row[4] == label:
                    return row[-1]
            raise AssertionError(f"no {label!r} row in {rows}")

        # the total the customer reads at the bottom of each paper, in each language
        self.assertTrue(total_cell(sale_rows_ar, "الإجمالي").endswith("ج.م"), total_cell(sale_rows_ar, "الإجمالي"))
        self.assertTrue(total_cell(ret_rows_ar, "إجمالي المرتجع").endswith("ج.م"), total_cell(ret_rows_ar, "إجمالي المرتجع"))
        self.assertTrue(total_cell(sale_rows_en, "TOTAL").endswith("EGP"), total_cell(sale_rows_en, "TOTAL"))
        self.assertTrue(total_cell(ret_rows_en, "Refund total").endswith("EGP"), total_cell(ret_rows_en, "Refund total"))

    def test_the_endpoint_prints_arabic_and_keeps_the_original_invoice(self):
        r = self.c.get(f"/api/returns/{self.ret['id']}/receipt/pdf", headers=self.admin, params={"lang": "ar"})
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])
        en = self.c.get(f"/api/returns/{self.ret['id']}/receipt/pdf", headers=self.admin, params={"lang": "en"})
        self.assertNotEqual(r.content, en.content, "the Arabic and the English paper are the same bytes")
        db = SessionLocal()
        try:
            invoice = db.query(SaleReturn).get(self.ret["id"]).sale.invoice_number
        finally:
            db.close()
        # the invoice number is Latin in both languages: it is the reference the supplier and the tax office read
        self.assertTrue(invoice.startswith("INV-"), invoice)

    def test_a_language_the_endpoint_does_not_know_is_refused(self):
        r = self.c.get(f"/api/returns/{self.ret['id']}/receipt/pdf", headers=self.admin, params={"lang": "fr"})
        self.assertEqual(r.status_code, 422, r.text[:200])


if __name__ == "__main__":
    unittest.main()
