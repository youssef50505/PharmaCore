"""The two guards on the VAT return screen read fields the API now sends (#2210).

`tax_rate` is the rate the month was **charged at**, read from the lines that were charged: the settings table keeps
one value with no history, so reading it would answer "what is the rate today" and print it against an old month.
Every case answers something explicit - a number, or `null` with a reason and the evidence:

    single rate      -> 14.0
    two rates        -> null, "multiple_rates", tax_rates_seen [5.0, 14.0]
    a line with none -> null, "rate_not_stored", lines_without_rate
    nothing taxable  -> null, "no_taxable_lines"

`refund_gap` / `refund_gap_vat` are the money and the VAT the ledger refunded that no return row explains: a
whole-invoice refund writes no `SaleReturn`, so the VAT book cannot say which treatment it came out of.

Each case lives in its own month so one fixture cannot answer for another.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatguards_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'g.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, SaleReturn, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class VatReportGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # the demo seed writes its own sales; this file reads one month at a time and every month has to hold
            # exactly what the case put there
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med = {}
            for name, treatment in (("G-TAX", "shop"), ("G-TAX2", "shop"), ("G-EXM", "exempt")):
                med = Medicine(name_en=name, name_ar=name, barcode=name, purchase_price=50, selling_price=100,
                               min_stock=0, tax_treatment=treatment, egs_tax_code="EG-200002-02")
                db.add(med)
                db.flush()
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"B-{name}", quantity=200,
                                     loose_units=0, initial_quantity=200, purchase_price=50,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
                cls.med[name] = med.id
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"   # stated here, not inherited: the months below are charged at 14 and at 5
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # helpers ---------------------------------------------------------------------------------------------------
    def _sell(self, month, medicine="G-TAX", quantity=1, rate=14):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000.0,
                "items": [{"medicine_id": self.med[medicine], "quantity": quantity}]}
        if rate is not None:
            body["tax_rate"] = rate
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.id == sale["id"]).one()
            row.created_at = datetime(month[0], month[1], 15, 12, 0, 0)
            if rate is None:   # a line whose rate was never stored: the column stays NULL, the treatment does not
                for item in db.query(SaleItem).filter(SaleItem.sale_id == sale["id"]).all():
                    item.tax_rate_pct = None
            db.commit()
        finally:
            db.close()
        return sale["id"]

    def _report(self, month):
        label = f"{month[0]:04d}-{month[1]:02d}"
        r = self.c.get(f"/api/reports/vat?month={label}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # the rate --------------------------------------------------------------------------------------------------
    def test_a_month_charged_at_one_rate_reports_it(self):
        self._sell((2025, 1), rate=14)
        body = self._report((2025, 1))
        self.assertEqual(14.0, body["tax_rate"], body)
        self.assertEqual("single_rate", body["tax_rate_reason"])
        self.assertEqual([14.0], body["tax_rates_seen"])
        self.assertEqual(0, body["lines_without_rate"])

    def test_a_month_with_two_rates_says_so_and_picks_neither(self):
        # The two rates in one month are the shop's rate changing between the two sales, which is the way it happens:
        # a sale may not state a rate the shop does not charge, so it cannot be produced by overriding one sale.
        self._sell((2025, 2), rate=14)
        self._set_shop_rate(5)
        self._sell((2025, 2), medicine="G-TAX2", rate=5)
        self._set_shop_rate(14)
        body = self._report((2025, 2))
        self.assertIsNone(body["tax_rate"], body)
        self.assertEqual("multiple_rates", body["tax_rate_reason"])
        self.assertEqual([5.0, 14.0], body["tax_rates_seen"])

    def _set_shop_rate(self, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").one()
            row.value = str(rate)
            db.commit()
        finally:
            db.close()

    def test_a_taxable_line_with_no_rate_is_not_read_as_one_rate(self):
        self._sell((2025, 3), rate=14)
        self._sell((2025, 3), medicine="G-TAX2", rate=None)
        body = self._report((2025, 3))
        self.assertIsNone(body["tax_rate"], body)
        self.assertEqual("rate_not_stored", body["tax_rate_reason"])
        self.assertEqual(1, body["lines_without_rate"])
        self.assertEqual([14.0], body["tax_rates_seen"])

    def test_a_month_with_nothing_taxable_says_there_is_no_rate_to_report(self):
        self._sell((2025, 4), medicine="G-EXM", rate=None)
        body = self._report((2025, 4))
        self.assertIsNone(body["tax_rate"], body)
        self.assertEqual("no_taxable_lines", body["tax_rate_reason"])
        self.assertEqual([], body["tax_rates_seen"])

    # the refund gap --------------------------------------------------------------------------------------------
    def test_a_return_with_an_invoice_leaves_no_gap(self):
        sale_id = self._sell((2025, 5), quantity=2, rate=14)
        db = SessionLocal()
        try:
            item_id = db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id).one()[0]
        finally:
            db.close()
        back = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                           json={"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "one box back"})
        self.assertEqual(200, back.status_code, back.text)
        body = self._report((2025, 5))
        self.assertAlmostEqual(0.0, float(body["refund_gap"]), places=2, msg=body)
        self.assertAlmostEqual(0.0, float(body["refund_gap_vat"]), places=2, msg=body)

    def test_a_whole_invoice_refund_has_a_reversing_entry_and_still_no_return_document(self):
        sale_id = self._sell((2025, 6), quantity=1, rate=14)   # 100.00 net, 14.00 VAT
        # the money goes back today, so today's month is where the reversal sits - the sale keeps its own month.
        # Another case in this file also refunds into that month, so the facts below are read as the change this
        # one refund made, and the 100.00 / 14.00 they pin are this invoice's own.
        today = clock.today()
        before = self._report((today.year, today.month))
        refunded = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h, json={"reason": "whole invoice"})
        self.assertEqual(200, refunded.status_code, refunded.text)
        body = self._report((today.year, today.month))
        # #2202 gave the whole-invoice refund an entry dated the day the drawer paid the money out, so nothing is
        # left unexplained: the net sale and its VAT both come off the month of the payout, and the gap is zero.
        self.assertAlmostEqual(0.0, float(body["refund_gap"]), places=2, msg=body)
        self.assertAlmostEqual(14.00, float(body["tax_refunded"]) - float(before["tax_refunded"]), places=2, msg=body)
        self.assertAlmostEqual(-14.00, float(body["net_tax_due"]) - float(before["net_tax_due"]), places=2, msg=body)
        db = SessionLocal()
        try:
            # #2217: لما المرتجع الكامل ياخد مستند، الرقم ده يبقى 1. لحد ساعتها المستند ناقص والحارس الصح هو refunds_without_document مش refund_gap.
            self.assertEqual(0, db.query(SaleReturn).filter(SaleReturn.sale_id == sale_id).count())
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
