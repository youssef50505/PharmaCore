"""A return of an exempt line hands back no VAT, and the slip says which line was exempt (#1683).

A mixed bill carries VAT on the taxable line only, and the money follows the line: returning the exempt medicine
must not give back tax it never carried, and returning the taxed one must give back exactly its 14.00. Pro-rating
the bill's tax by the amount refunded spread the taxed line's VAT over the exempt one, so a shop refunded tax on an
exempt supply and under-refunded the taxable line. The receipt also printed a plain line and one invoice tax figure,
so the customer could not see which item carried the VAT.

Hand-computed: two lines at 100.00, one at 14% and one exempt -> 214.00 to pay. The exempt line refunds 100.00 and
no VAT; the taxed line refunds 114.00 and gives back 14.00. Isolated temporary SQLite.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exempt_ret_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ex.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is not installed in this image")
class ExemptLineReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="TAXABLE-ITEM", name_ar="صنف خاضع", barcode="EXR-TAX-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                             # a medicine row defaults to exempt, so a line this test wants taxed says so itself
                             tax_treatment="shop", tax_reason_code="shop_default")
            exempt = Medicine(name_en="EXEMPT-MED", name_ar="دواء معفى", barcode="EXR-TAX-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([plain, exempt])
            db.flush()
            for med, lot in ((plain, "EXR-B1"), (exempt, "EXR-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=50, loose_units=0,
                                     initial_quantity=50, purchase_price=40,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.plain_id, cls.exempt_id = plain.id, exempt.id
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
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

    def mixed_sale(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000,
            "items": [{"medicine_id": self.plain_id, "quantity": 1},
                      {"medicine_id": self.exempt_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return body.get("sale", body)

    def exempt_only_sale(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000,
            "items": [{"medicine_id": self.exempt_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return body.get("sale", body)

    def vat_balance(self):
        today = clock.today()
        with SessionLocal() as db:
            tb = ledger.trial_balance(ledger.journal(db, today, today))
        return Decimal(str(next((a["balance"] for a in tb["accounts"] if a["code"] == "2100"), 0)))

    def _return(self, sale, medicine_id):
        item = next(it for it in sale["items"] if it["medicine_id"] == medicine_id)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": 1}], "reason": "مرتجع"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_the_mixed_bill_charges_vat_on_the_taxable_line_only(self):
        sale = self.mixed_sale()
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2)
        self.assertAlmostEqual(float(sale["total_amount"]), 214.00, places=2)

    def test_returning_the_exempt_line_hands_back_no_vat(self):
        sale = self.mixed_sale()
        before = self.vat_balance()
        body = self._return(sale, self.exempt_id)
        self.assertAlmostEqual(float(body["refund_amount"]), 100.00, places=2)
        # nothing goes back to the VAT account: the exempt line never carried any
        self.assertAlmostEqual(float(before - self.vat_balance()), 0.00, places=2)

    def test_returning_the_taxed_line_hands_back_its_14(self):
        sale = self.mixed_sale()
        before = self.vat_balance()
        body = self._return(sale, self.plain_id)
        self.assertAlmostEqual(float(body["refund_amount"]), 114.00, places=2)
        self.assertAlmostEqual(float(self.vat_balance() - before), 14.00, places=2)

    def test_the_return_json_states_the_exempt_lines_own_tax(self):
        """The screen reads this payload, so it has to say what the paper says: an exempt line hands back no VAT."""
        sale = self.mixed_sale()
        body = self._return(sale, self.exempt_id)
        self.assertAlmostEqual(float(body["tax_amount"]), 0.00, places=2)
        self.assertAlmostEqual(float(body["net_amount"]), 100.00, places=2)

    def test_the_return_json_states_the_taxed_lines_own_14(self):
        sale = self.mixed_sale()
        body = self._return(sale, self.plain_id)
        self.assertAlmostEqual(float(body["tax_amount"]), 14.00, places=2)
        self.assertAlmostEqual(float(body["net_amount"]), 100.00, places=2)

    def test_the_slip_marks_the_exempt_line(self):
        sale = self.mixed_sale()
        r = self.c.get(f"/api/sales/{sale['id']}/receipt/pdf", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        pdf = TMP / "mixed.pdf"
        pdf.write_bytes(r.content)
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
        # The item name stays exactly as the customer reads it on the box: no marker is appended to it. The
        # exemption is said once, under the totals, and only because this bill is mixed (main agent decision,
        # 7 Dec 2026). This test used to look for "(exempt)" on the line itself.
        self.assertIn("EXEMPT-MED", text)
        self.assertNotIn("EXEMPT-MED (exempt)", text, "the name is printed plain")
        self.assertEqual(text.count("Exempt items carry no VAT"), 1, "said once for the bill, not once per line")
        self.assertIn("TAXABLE-ITEM", text)
        self.assertIn("14.00", text)
        self.assertIn("214.00", text)


    def test_an_all_exempt_bill_carries_no_note(self):
        sale = self.exempt_only_sale()
        r = self.c.get(f"/api/sales/{sale['id']}/receipt/pdf", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        pdf = TMP / "all-exempt.pdf"
        pdf.write_bytes(r.content)
        text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
        # nothing on this bill was taxed, so the sentence that separates the two kinds of line has nothing to
        # separate, and a note on a bill with no tax line only raises a question the receipt then does not answer
        self.assertNotIn("Exempt items carry no VAT", text)
        # Repointed: this used to assert the bill carried no "(exempt)" anywhere, because the treatment was said once
        # for a mixed bill and never on the line. An all-exempt bill is the ordinary bill in a pharmacy, so the line
        # itself now says what it is - the customer holding it has to be able to read why there is no VAT. What the
        # note asserts above is unchanged: the bill-wide sentence still has nothing to explain here.
        self.assertIn("(exempt)", text)


if __name__ == "__main__":
    unittest.main()
