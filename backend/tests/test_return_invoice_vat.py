"""A return with no original sale hands the VAT back, and both VAT books see the same return (#2074, #2005).

The till's own return screen (`ReturnInvoice.tsx`) posts to `/api/returns`, which stores no `sale_id`. Since #1992
the return line does name the sale line it came off, so the line's own tax and treatment are one lookup away - but
the route refunds the net and the reports read no tax from it: 1 box at 200.00 net with 14% VAT is a 228.00 invoice,
the customer hands the box back and gets 200.00, and the shop still owes the state the 28.00 on a sale it reversed.

Hand arithmetic, measured case: 200.00 net + 28.00 VAT = 228.00 refunded, 28.00 of VAT, net 200.00. An exempt line
of 100.00 hands back 100.00 and no VAT. A mixed bill of 100.00 taxable + 100.00 exempt carries 14.00 of VAT, and
returning its exempt line leaves the taxable 100.00 where it was.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retvat_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.finance.ledger import journal, trial_balance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReturnInvoiceVatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            taxed200 = Medicine(name_en="RIV-TAXED-200", name_ar="خاضع ٢٠٠", barcode="RIV-T1",
                                purchase_price=80, selling_price=200, min_stock=0, egs_tax_code="EG-200002-02",
                                tax_treatment="shop", tax_reason_code="shop_default")
            taxed100 = Medicine(name_en="RIV-TAXED-100", name_ar="خاضع ١٠٠", barcode="RIV-T2",
                                purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                                tax_treatment="shop", tax_reason_code="shop_default")
            exempt = Medicine(name_en="RIV-EXEMPT-100", name_ar="معفى ١٠٠", barcode="RIV-E1",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            once = Medicine(name_en="RIV-ONCE-100", name_ar="مرة واحدة", barcode="RIV-O1",
                            purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                            tax_treatment="shop", tax_reason_code="shop_default")
            db.add_all([taxed200, taxed100, exempt, once])
            db.flush()
            for med, lot in ((taxed200, "RIV-B1"), (taxed100, "RIV-B2"), (exempt, "RIV-B3"), (once, "RIV-B4")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=50, loose_units=0,
                                     initial_quantity=50, purchase_price=40,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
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

    # helpers -----------------------------------------------------------------

    def _sell(self, items):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return body.get("sale", body)

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
        finally:
            db.close()

    def _return_without_invoice(self, name_en, quantity=1):
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash",
            "items": [{"medicine_id": self._med_id(name_en), "quantity": quantity}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _vat(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _vat_treat(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat-by-treatment?date_from={month}-01&date_to={clock.today().isoformat()}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _vat_payable(self):
        """Account 2100 in the ledger: a sale credits it with the VAT it charged, a refund that hands the VAT back
        debits it with the same figure. Both sides are read, because the balance of the two cancels to nothing on a
        sale and its full return - which is the point, and no evidence that either side moved."""
        db = SessionLocal()
        try:
            tb = trial_balance(journal(db, clock.today(), clock.today()))
        finally:
            db.close()
        row = {a["code"]: a for a in tb["accounts"]}.get("2100")
        if row is None:
            return {"debit": Decimal("0"), "credit": Decimal("0"), "balance": Decimal("0")}
        return {k: Decimal(str(row[k])) for k in ("debit", "credit", "balance")}

    def _line_id(self, sale_id, name_en):
        db = SessionLocal()
        try:
            med_id = db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id,
                                                SaleItem.medicine_id == med_id).first()[0]
        finally:
            db.close()

    # #2074: the money -------------------------------------------------------

    def test_a_price_the_pharmacist_types_is_what_the_customer_leaves_with(self):
        """A typed price is gross: 114.00 typed on a 14% medicine is 100.00 net and 14.00 of VAT inside it, and the
        customer walks out with 114.00 - never 114.00 with the VAT added on top."""
        before_vat = self._vat()
        self._sell([{"medicine_id": self._med_id("RIV-TAXED-200"), "quantity": 1}])
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash",
            "items": [{"medicine_id": self._med_id("RIV-TAXED-200"), "quantity": 1, "unit_price": 114}]})
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        self.assertAlmostEqual(float(ret["refund_amount"]), 114.00, places=2, msg=f"{ret}")
        self.assertAlmostEqual(float(ret["tax_amount"]), 14.00, places=2, msg=f"the VAT is inside the typed figure: {ret}")
        self.assertAlmostEqual(float(ret["net_amount"]), 100.00, places=2, msg=f"{ret}")
        after_vat = self._vat()
        self.assertAlmostEqual(float(after_vat["tax_refunded"]) - float(before_vat["tax_refunded"]), 14.00, places=2,
                               msg=f"the report hands back the VAT that was inside the typed figure: {after_vat}")

    def test_an_invoice_less_return_hands_back_the_vat(self):
        """200.00 net + 14% is a 228.00 box. The customer hands it back without the invoice: 228.00 back, 28.00 of
        VAT in it, and the 28.00 leaves account 2100."""
        before_vat, before_2100 = self._vat(), self._vat_payable()
        sale = self._sell([{"medicine_id": self._med_id("RIV-TAXED-200"), "quantity": 1}])
        self.assertAlmostEqual(float(sale["tax_amount"]), 28.00, places=2)
        self.assertAlmostEqual(float(sale["total_amount"]), 228.00, places=2)
        ret = self._return_without_invoice("RIV-TAXED-200")
        self.assertAlmostEqual(float(ret["refund_amount"]), 228.00, places=2,
                               msg=f"the customer paid 228.00 and gets 228.00: {ret}")
        self.assertAlmostEqual(float(ret["tax_amount"]), 28.00, places=2,
                               msg=f"the VAT inside the refund is the VAT on the returned line: {ret}")
        self.assertAlmostEqual(float(ret["net_amount"]), 200.00, places=2, msg=f"{ret}")
        after_vat, after_2100 = self._vat(), self._vat_payable()
        self.assertAlmostEqual(float(after_vat["tax_refunded"]) - float(before_vat["tax_refunded"]), 28.00, places=2,
                               msg=f"the VAT report gives the 28.00 back: {after_vat}")
        self.assertAlmostEqual(float(after_vat["net_tax_due"]) - float(before_vat["net_tax_due"]), 0.00, places=2,
                               msg="the sale and its return cancel: no VAT is due on goods that came back")
        self.assertAlmostEqual(float(after_2100["debit"] - before_2100["debit"]), 28.00, places=2,
                               msg=f"account 2100 is debited with the VAT the return hands back: {after_2100}")
        self.assertAlmostEqual(float(after_2100["credit"] - before_2100["credit"]), 28.00, places=2,
                               msg=f"the sale credited the same 28.00: {after_2100}")

    # #2005: the two books ---------------------------------------------------

    def test_both_vat_reports_see_an_invoice_less_return(self):
        """The mixed bill is 100.00 taxable + 100.00 exempt with 14.00 of VAT. Its exempt line comes back without the
        invoice: the exempt base falls by 100.00, the taxable base keeps its 100.00, and the two reports agree."""
        before_vat, before_treat = self._vat(), self._vat_treat()
        sale = self._sell([{"medicine_id": self._med_id("RIV-TAXED-100"), "quantity": 1},
                           {"medicine_id": self._med_id("RIV-EXEMPT-100"), "quantity": 1}])
        self.assertAlmostEqual(float(sale["tax_amount"]), 14.00, places=2)
        ret = self._return_without_invoice("RIV-EXEMPT-100")
        self.assertAlmostEqual(float(ret["refund_amount"]), 100.00, places=2,
                               msg=f"an exempt line hands back its net and no VAT: {ret}")
        self.assertAlmostEqual(float(ret["tax_amount"]), 0.00, places=2, msg=f"{ret}")
        after_vat, after_treat = self._vat(), self._vat_treat()
        self.assertAlmostEqual(float(after_vat["taxable_sales"]) - float(before_vat["taxable_sales"]), 100.00, places=2,
                               msg=f"the taxable base is the taxable line, untouched by an exempt return: {after_vat}")
        self.assertAlmostEqual(float(after_vat["exempt_sales"]) - float(before_vat["exempt_sales"]), 0.00, places=2,
                               msg=f"the exempt line came back, so no exempt sales are left: {after_vat}")
        self.assertAlmostEqual(float(after_treat["taxable_turnover"]) - float(before_treat["taxable_turnover"]),
                               100.00, places=2, msg=f"the treatment book prints the same base: {after_treat}")
        self.assertAlmostEqual(float(after_treat["exempt_turnover"]) - float(before_treat["exempt_turnover"]),
                               0.00, places=2, msg=f"{after_treat}")
        self.assertAlmostEqual(float(after_vat["taxable_sales"]), float(after_treat["taxable_turnover"]), places=2,
                               msg=f"the two reports disagree on taxable turnover: {after_vat} vs {after_treat}")
        self.assertAlmostEqual(float(after_vat["exempt_sales"]), float(after_treat["exempt_turnover"]), places=2,
                               msg=f"the two reports disagree on exempt turnover: {after_vat} vs {after_treat}")
        self.assertAlmostEqual(float(after_vat["net_tax_due"]), float(after_treat["output_vat"]), places=2,
                               msg=f"the two reports disagree on the VAT itself: {after_vat} vs {after_treat}")

    def test_a_taxed_invoice_less_return_makes_the_three_numbers_agree(self):
        """#2074's acceptance: the report's `tax_refunded`, the treatment book's `output_vat` and account 2100 all move
        by the same 28.00 on the same return, once."""
        before_vat, before_treat, before_2100 = self._vat(), self._vat_treat(), self._vat_payable()
        self._sell([{"medicine_id": self._med_id("RIV-TAXED-200"), "quantity": 1}])
        self._return_without_invoice("RIV-TAXED-200")
        after_vat, after_treat, after_2100 = self._vat(), self._vat_treat(), self._vat_payable()
        refunded = float(after_vat["tax_refunded"]) - float(before_vat["tax_refunded"])
        self.assertAlmostEqual(refunded, 28.00, places=2, msg=f"the report hands the VAT back once: {after_vat}")
        self.assertAlmostEqual(float(after_treat["output_vat"]) - float(before_treat["output_vat"]), 0.00, places=2,
                               msg=f"the sale and its return cancel in the treatment book: {after_treat}")
        self.assertAlmostEqual(float(after_2100["debit"] - before_2100["debit"]), refunded, places=2,
                               msg=f"account 2100 is debited by the figure the report gives back: {after_2100}")
        self.assertAlmostEqual(float(after_vat["refunded_sales"]) - float(before_vat["refunded_sales"]), 200.00,
                               places=2, msg=f"the net of the refund, counted once: {after_vat}")
        self.assertAlmostEqual(float(after_vat["taxable_sales"]) - float(before_vat["taxable_sales"]), 0.00, places=2,
                               msg=f"the returned taxable line leaves no taxable sales behind: {after_vat}")

    # the identities that already held stay as they are ----------------------

    def test_an_invoice_linked_return_still_refunds_the_gross_and_its_own_vat(self):
        before_vat = self._vat()
        sale = self._sell([{"medicine_id": self._med_id("RIV-TAXED-200"), "quantity": 1}])
        line = self._line_id(sale["id"], "RIV-TAXED-200")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": 1}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        self.assertAlmostEqual(float(ret["refund_amount"]), 228.00, places=2, msg=f"{ret}")
        self.assertAlmostEqual(float(ret["tax_amount"]), 28.00, places=2, msg=f"{ret}")
        after_vat = self._vat()
        self.assertAlmostEqual(float(after_vat["tax_refunded"]) - float(before_vat["tax_refunded"]), 28.00, places=2)

    def test_the_same_box_cannot_come_back_twice_without_an_invoice(self):
        """The line the return names is the line the allowance counts, so one box is one refund either way."""
        self._sell([{"medicine_id": self._med_id("RIV-ONCE-100"), "quantity": 1}])
        self._return_without_invoice("RIV-ONCE-100")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash",
            "items": [{"medicine_id": self._med_id("RIV-ONCE-100"), "quantity": 1}]})
        self.assertEqual(r.status_code, 409, r.text)


if __name__ == "__main__":
    unittest.main()
