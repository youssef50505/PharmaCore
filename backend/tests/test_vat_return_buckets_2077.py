"""A refund leaves the treatment of the line it gives back, whatever the return's header says (#2077 QC).

The QC measured the return the pharmacy files for the tax authority against the ledger, five ways: a return tied to
an invoice, a full one, a partial one, one made after the drawer was closed, and a return invoice the counter raises
on its own. The tax side held in all five (tax collected = the sales' own tax to the piastre, and 2100 = -net due).
The base did not: a refund with no sale on its header came off the taxable base, so a bill of 200.00 taxable and
100.00 exempt with the exempt line given back reported 100.00 taxable against 28.00 of tax - 28% on a 14% sale, and
the other VAT book (vat-by-treatment) still said 200.00.

The monthly report's base is now only ever reduced by a refund that has a line behind it, on that line's treatment.
The one refund that may still come off the taxable base is the one whose return lines name no sale line at all: it
has no treatment to read, and assuming an exemption the rows do not prove must not be done on a return. Anything else
the book cannot place is reported as `refund_gap` for the paper to warn about, never moved into a bucket of its own.

Hand arithmetic for the bill used here: 200.00 taxable at 14% = 28.00 of VAT, plus 100.00 exempt, total 328.00.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatret_"))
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


class VatReturnBucketsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            taxable = Medicine(name_en="RET-TAXABLE", name_ar="صنف خاضع", barcode="VR-TAX-01",
                               purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            exempt = Medicine(name_en="RET-EXEMPT", name_ar="دواء معفى", barcode="VR-TAX-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([taxable, exempt])
            db.flush()
            for med, lot in ((taxable, "VR-B1"), (exempt, "VR-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=200, loose_units=0,
                                     initial_quantity=200, purchase_price=40,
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

    # ---- helpers ------------------------------------------------------------------------------------------------
    def _med(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
        finally:
            db.close()

    def _sell(self, items):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return body.get("sale", body)

    def _bill(self):
        """200.00 taxable + 100.00 exempt: 28.00 of VAT, 328.00 paid."""
        sale = self._sell([{"medicine_id": self._med("RET-TAXABLE"), "quantity": 2},
                           {"medicine_id": self._med("RET-EXEMPT"), "quantity": 1}])
        self.assertAlmostEqual(float(sale["tax_amount"]), 28.00, places=2, msg=str(sale))
        return sale

    def _line(self, sale, name_en):
        db = SessionLocal()
        try:
            from app.models import SaleItem
            med = self._med(name_en)
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale["id"],
                                                SaleItem.medicine_id == med).first()[0]
        finally:
            db.close()

    def _vat(self):
        month = clock.today().isoformat()[:7]
        r = self.c.get(f"/api/reports/vat?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _treat(self):
        first = clock.today().replace(day=1)
        r = self.c.get(f"/api/reports/vat-by-treatment?date_from={first.isoformat()}"
                       f"&date_to={clock.today().isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _delta(self, before, after, keys):
        return {k: round(float(after[k]) - float(before[k]), 2) for k in keys}

    def _linked_return(self, sale, name_en, quantity=1):
        line = self._line(sale, name_en)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": quantity}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    KEYS = ("taxable_sales", "exempt_sales", "zero_rated_sales", "tax_collected", "tax_refunded", "net_tax_due")

    # ---- 1. a return tied to its invoice, full ---------------------------------------------------------------
    def test_a_full_return_of_the_exempt_line_leaves_the_taxable_base_alone(self):
        before, before_t = self._vat(), self._treat()
        sale = self._bill()
        self._linked_return(sale, "RET-EXEMPT")
        after, after_t = self._vat(), self._treat()
        self.assertEqual(self._delta(before, after, self.KEYS),
                         {"taxable_sales": 200.00, "exempt_sales": 0.00, "zero_rated_sales": 0.00,
                          "tax_collected": 28.00, "tax_refunded": 0.00, "net_tax_due": 28.00})
        self.assertAlmostEqual(float(after["refund_gap"]), 0.00, places=2,
                               msg="every refund here has a line behind it: nothing is left unplaced")
        self.assertEqual(self._delta(before_t, after_t, ("taxable_turnover", "exempt_turnover", "output_vat")),
                         {"taxable_turnover": 200.00, "exempt_turnover": 0.00, "output_vat": 28.00},
                         msg="the two VAT books must print one base for one month")

    # ---- 2. a return tied to its invoice, partial -------------------------------------------------------------
    def test_a_partial_return_keeps_the_part_the_customer_did_not_give_back(self):
        before = self._vat()
        sale = self._sell([{"medicine_id": self._med("RET-TAXABLE"), "quantity": 2},
                           {"medicine_id": self._med("RET-EXEMPT"), "quantity": 2}])
        self._linked_return(sale, "RET-EXEMPT", quantity=1)
        after = self._vat()
        self.assertEqual(self._delta(before, after, self.KEYS),
                         {"taxable_sales": 200.00, "exempt_sales": 100.00, "zero_rated_sales": 0.00,
                          "tax_collected": 28.00, "tax_refunded": 0.00, "net_tax_due": 28.00},
                         msg="one exempt unit came back, one stayed sold: 200.00 taxable, 100.00 exempt")
        self.assertAlmostEqual(float(after["refund_gap"]), 0.00, places=2)

    # ---- 3. a return made after the drawer was closed ---------------------------------------------------------
    def test_a_return_after_the_shift_is_closed_books_the_same_way(self):
        before = self._vat()
        sale = self._bill()
        db = SessionLocal()
        try:
            sid = db.query(Shift.id).filter(Shift.status == "open").order_by(Shift.id.desc()).first()[0]
        finally:
            db.close()
        r = self.c.post(f"/api/shifts/{sid}/close", headers=self.h, json={"counted_cash": 0, "difference_reason": "test close"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(r.status_code, 200, r.text)
        self._linked_return(sale, "RET-EXEMPT")
        after = self._vat()
        self.assertEqual(self._delta(before, after, self.KEYS),
                         {"taxable_sales": 200.00, "exempt_sales": 0.00, "zero_rated_sales": 0.00,
                          "tax_collected": 28.00, "tax_refunded": 0.00, "net_tax_due": 28.00},
                         msg="a refund on the next day's drawer still leaves the treatment it came out of")
        self.assertAlmostEqual(float(after["refund_gap"]), 0.00, places=2)

    # ---- 4. a return invoice with no sale on its header -------------------------------------------------------
    def test_a_return_with_no_invoice_on_its_header_is_not_taken_off_the_taxable_base(self):
        """The counter's own return invoice (`POST /api/returns`): its header carries no sale, so the book cannot
        place it and the monthly report used to take the whole refund off the taxable base. It must never do that:
        the base stays 200.00 and the refund is reported as a gap for the paper to warn about."""
        before = self._vat()
        self._bill()
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "counter return",
            "items": [{"medicine_id": self._med("RET-EXEMPT"), "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        after = self._vat()
        self.assertAlmostEqual(float(after["taxable_sales"]) - float(before["taxable_sales"]), 200.00, places=2,
                               msg="the exempt line was given back: the taxable base is still the taxable line")
        self.assertAlmostEqual(float(after["exempt_sales"]) - float(before["exempt_sales"]), 0.00, places=2,
                               msg="the exempt line came back: nothing of it is left in the exempt base")
        self.assertAlmostEqual(float(after["refund_gap"]) - float(before["refund_gap"]), 0.00, places=2,
                               msg="the book places it, so it is not also reported as a gap")

    # ---- 5. a refund with no sale line at all: the medicine still says the treatment ------------------------
    def test_a_refund_with_no_sale_line_goes_to_the_treatment_of_the_medicine(self):
        """A return line entered with its own price records no sale line, so there is no sale line to read. The
        medicine it gave back is still known, and it is exempt: the refund leaves the exempt base. Putting it on the
        taxable base instead would report 100.00 of taxable sales against 28.00 of tax - 28% on a 14% sale."""
        before = self._vat()
        self._bill()
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "no sale line",
            "items": [{"medicine_id": self._med("RET-EXEMPT"), "quantity": 1, "unit": "box", "unit_price": 100.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        after = self._vat()
        self.assertEqual(self._delta(before, after, self.KEYS),
                         {"taxable_sales": 200.00, "exempt_sales": 0.00, "zero_rated_sales": 0.00,
                          "tax_collected": 28.00, "tax_refunded": 0.00, "net_tax_due": 28.00},
                         msg="an exempt medicine given back leaves the exempt base, never the taxable one")
        self.assertAlmostEqual(float(after["refund_gap"]) - float(before["refund_gap"]), 0.00, places=2,
                               msg="the medicine names the treatment, so there is nothing left to report as a gap")

    # ---- 6. the QC's own scenario: two invoices, the return priced on the counter's own return -----------------
    def test_the_qc_scenario_two_invoices_and_a_priced_return_on_the_exempt_line(self):
        """Invoice A: 200.00 taxable + 100.00 exempt. Invoice B: the same exempt medicine again. The counter returns
        one exempt unit with its own price, which records no sale line."""
        before = self._vat()
        self._bill()
        self._sell([{"medicine_id": self._med("RET-EXEMPT"), "quantity": 1}])
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "qc scenario",
            "items": [{"medicine_id": self._med("RET-EXEMPT"), "quantity": 1, "unit": "box", "unit_price": 100.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        after = self._vat()
        self.assertEqual(self._delta(before, after, self.KEYS),
                         {"taxable_sales": 200.00, "exempt_sales": 100.00, "zero_rated_sales": 0.00,
                          "tax_collected": 28.00, "tax_refunded": 0.00, "net_tax_due": 28.00},
                         msg="two exempt units sold and one given back: 200.00 taxable and 100.00 exempt left")
        self.assertAlmostEqual(float(after["refund_gap"]) - float(before["refund_gap"]), 0.00, places=2)


    # ---- 7. an invoice refunded in one step: no return row, and the base must still come down ---------------
    def test_a_whole_invoice_refund_leaves_the_taxable_base_and_the_tax(self):
        """`POST /api/sales/{id}/refund` refunds an invoice without writing a return, so the book still counts it as
        sold. The report must not: 200.00 taxable and 28.00 of VAT given back is 0.00 of each, matching the ledger."""
        before = self._vat()
        sale = self._sell([{"medicine_id": self._med("RET-TAXABLE"), "quantity": 2}])
        self.assertAlmostEqual(float(sale["tax_amount"]), 28.00, places=2, msg=str(sale))
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        after = self._vat()
        self.assertEqual(self._delta(before, after, self.KEYS),
                         {"taxable_sales": 0.00, "exempt_sales": 0.00, "zero_rated_sales": 0.00,
                          "tax_collected": 28.00, "tax_refunded": 28.00, "net_tax_due": 0.00},
                         msg="the invoice came back whole: no taxable base and no tax left from it")
        self.assertAlmostEqual(float(after["refunded_sales"]) - float(before["refunded_sales"]), 200.00, places=2)
        self.assertAlmostEqual(float(after["refund_gap"]) - float(before["refund_gap"]), 0.00, places=2,
                               msg="the invoice's own lines say which treatment it was sold under")


if __name__ == "__main__":
    unittest.main()
