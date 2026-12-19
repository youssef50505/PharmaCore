"""The taxable lines that carry no rate, with their money (#2160).

A month whose base is almost entirely lines with no stored rate printed a single net and a small tax and said nothing
about it: 15,956.70 of base against 28.00 of tax on a paper that goes to the tax authority, where 98% of the base was
never given a rate. The count alone (`lines_without_rate`) does not say how much money is unexplained, so the return
now sends `lines_without_rate_net` on the same per-line basis the base is built from.
"""
import os
import sys
import tempfile
import unittest
import warnings
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatnorate_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'norate.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Medicine, MedicineBatch, Sale, SaleItem, SaleReturn, Shift,  # noqa: E402
                        ShiftMember, StockMovement, SystemSetting)
from sqlalchemy.exc import SAWarning  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class VatLinesWithoutRate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # every month here holds exactly what its own case put there
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="NR-TAX", name_ar="بلا نسبة", barcode="NR-TAX", purchase_price=100,
                           selling_price=100, min_stock=0, tax_treatment="shop", egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="NR-B", quantity=200,
                                 loose_units=0, initial_quantity=200, purchase_price=100,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            cls.med_id = med.id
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

    def _sell(self, month, quantity, rate, stored_rate=True):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000.0,
                "items": [{"medicine_id": self.med_id, "quantity": quantity}]}
        if rate is not None:
            body["tax_rate"] = rate
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(200, r.status_code, r.text)
        sale_id = r.json()["id"]
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.id == sale_id).one()
            row.created_at = datetime(month[0], month[1], 15, 12, 0, 0)
            if not stored_rate:
                # a line written without the per-line rate column: the API stores 0.00 when the rate is left out, so
                # the only way a line carries no rate at all is data from before the column existed (the seed's shape)
                for item in row.items:
                    item.tax_rate_pct = None
            db.commit()
        finally:
            db.close()
        return sale_id

    def _return(self, sale_id, month, quantity=1):
        db = SessionLocal()
        try:
            item_id = db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id).first()[0]
        finally:
            db.close()
        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item_id, "quantity": quantity}], "reason": "one back"})
        self.assertEqual(200, r.status_code, r.text)
        db = SessionLocal()
        try:
            ret = db.query(SaleReturn).filter(SaleReturn.sale_id == sale_id).one()
            ret.created_at = datetime(month[0], month[1], 16, 12, 0, 0)
            db.commit()
        finally:
            db.close()

    def _report(self, month):
        r = self.c.get(f"/api/reports/vat?month={month[0]:04d}-{month[1]:02d}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def _refund_whole(self, sale_id, month):
        """The whole invoice goes back on `month`. A whole-invoice refund writes no SaleReturn row: its day is the
        first REFUND stock movement, so that is what the report reads and what this moves."""
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h, json={"reason": "all back"})
        self.assertEqual(200, r.status_code, r.text)
        db = SessionLocal()
        try:
            mov = (db.query(StockMovement)
                   .filter(StockMovement.reference_type == "REFUND", StockMovement.reference_id == sale_id).first())
            self.assertIsNotNone(mov, "the refund recorded no REFUND movement")
            mov.created_at = datetime(month[0], month[1], 16, 12, 0, 0)
            db.commit()
        finally:
            db.close()

    def test_a_refund_in_another_month_does_not_come_off_this_month(self):
        """A shop at 0%, two 200.00 invoices sold in November, one refunded in November and one in December: November
        still sold 200.00 of rate-less stock, so its rate-less net is 200.00. The refund subquery was read without
        its join condition, so every refunded invoice paired with every refund row and November took off both - it
        printed 0.00 (#2397)."""
        first = self._sell((2025, 5), 2, None, stored_rate=False)      # 200.00 sold in May
        second = self._sell((2025, 5), 2, None, stored_rate=False)     # 200.00 sold in May
        self._refund_whole(first, (2025, 5))                           # back in May
        self._refund_whole(second, (2025, 6))                          # back in June
        body = self._report((2025, 5))
        self.assertEqual(200.0, body["lines_without_rate_net"], body)
        self.assertEqual(200.0, body["taxable_sales"], body)

    def test_reading_the_report_does_not_cross_join_the_refunds(self):
        """A cartesian product warns before it prints a wrong figure, and a warning nobody reads is how the wrong
        figure shipped: reading the report must not raise SAWarning (#2397)."""
        sale = self._sell((2025, 7), 2, None, stored_rate=False)
        self._refund_whole(sale, (2025, 8))
        with warnings.catch_warnings():
            warnings.simplefilter("error", SAWarning)
            body = self._report((2025, 7))
        self.assertEqual(200.0, body["lines_without_rate_net"], body)

    def test_the_rate_less_component_never_exceeds_the_base_it_foots_into(self):
        """The rate-less net is a PART of the base, so it can never be larger than it (#2445). A December return of a
        November invoice's rate-less line comes off the base - the report walks on the movement date - but it never
        came off the component, because the component only knew the lines sold in its own month. The sheet then
        printed a part bigger than its whole."""
        september = self._sell((2025, 9), 2, None, stored_rate=False)    # 200.00 sold in September
        self._sell((2025, 10), 2, None, stored_rate=False)               # 200.00 sold in October
        self._return(september, (2025, 10), quantity=2)                  # ... and September's line comes back in October
        body = self._report((2025, 10))
        self.assertLessEqual(body["lines_without_rate_net"], body["taxable_sales"],
                             f"the rate-less part ({body['lines_without_rate_net']}) cannot be larger than the base "
                             f"it foots into ({body['taxable_sales']})")
        # and the two figures reconcile: what is left of the base is exactly the rated part
        self.assertAlmostEqual(body["taxable_sales"] - body["lines_without_rate_net"], 0.0, places=2, msg=body)

    def test_a_whole_invoice_refund_of_an_older_rate_less_line_comes_off_too(self):
        """The other way a line comes back: the invoice is marked refunded and no return row speaks for it, so the
        report reads the first REFUND movement. Same hole, same invariant (#2445) - the component is a part of the
        base, and the base already took this refund off in the month it happened."""
        march = self._sell((2025, 3), 2, None, stored_rate=False)     # 200.00 sold in March
        self._sell((2025, 4), 2, None, stored_rate=False)             # 200.00 sold in April
        self._refund_whole(march, (2025, 4))                          # the March invoice goes back in April
        body = self._report((2025, 4))
        self.assertLessEqual(body["lines_without_rate_net"], body["taxable_sales"],
                             f"the rate-less part ({body['lines_without_rate_net']}) cannot be larger than the base "
                             f"it foots into ({body['taxable_sales']})")
        self.assertAlmostEqual(body["taxable_sales"] - body["lines_without_rate_net"], 0.0, places=2, msg=body)

    def test_a_month_that_only_takes_a_rate_less_return_carries_a_negative_component(self):
        """A credit note in a later month (#2445). The sale was counted in the month it was made and the return comes
        off the month it happened, so a month that takes one back and sells nothing rate-less carries a NEGATIVE
        rate-less component. It is deliberate and it is not clamped to zero: the base took the same 200.00 off, and a
        part clamped to zero would stop footing into the base it belongs to."""
        february = self._sell((2024, 2), 2, None, stored_rate=False)     # 200.00 rate-less, sold in February
        self._sell((2024, 3), 4, 14)                                    # 400.00 at 14% in March, none rate-less
        self._return(february, (2024, 3), quantity=2)                   # February's line comes back in March
        body = self._report((2024, 3))
        self.assertEqual(400.0, body["taxable_sales"] - body["lines_without_rate_net"], body)
        self.assertEqual(-200.0, body["lines_without_rate_net"], body)
        self.assertEqual(200.0, body["taxable_sales"], body)

    def test_the_lines_with_no_rate_come_with_their_net(self):
        self._sell((2024, 9), 2, 14)      # 200.00 at 14%: 28.00 of tax
        self._sell((2024, 9), 1, None, stored_rate=False)   # 100.00 with no rate recorded at all
        body = self._report((2024, 9))
        self.assertEqual(1, body["lines_without_rate"], body)
        self.assertEqual(100.0, body["lines_without_rate_net"], body)
        self.assertEqual(300.0, body["taxable_sales"], body)
        self.assertEqual("rate_not_stored", body["tax_rate_reason"], body)
        # the two figures are the same base: the rate-less part is inside the taxable one
        self.assertLessEqual(body["lines_without_rate_net"], body["taxable_sales"])

    def test_a_return_on_a_rate_less_line_takes_its_money_off_the_figure(self):
        # 200.00 sold with no rate and 200.00 at 14%, then one box of the rate-less line comes back: the base is
        # 300.00 and the rate-less part of it is 100.00 - the sheet's two figures are on the same footing (#2160)
        rate_less = self._sell((2024, 11), 2, None, stored_rate=False)
        self._sell((2024, 11), 2, 14)
        self._return(rate_less, (2024, 11), quantity=1)
        body = self._report((2024, 11))
        self.assertEqual(1, body["lines_without_rate"], body)
        self.assertEqual(100.0, body["lines_without_rate_net"], body)
        self.assertEqual(300.0, body["taxable_sales"], body)
        # the rated 200.00 is the rest of the base: the two parts add up to it
        self.assertAlmostEqual(body["taxable_sales"], body["lines_without_rate_net"] + 200.0, places=2, msg=body)

    def test_a_line_sold_without_a_rate_is_stored_with_no_rate(self):
        # "no rate" and "a rate of zero" are two different facts: a line sold without one is stored with none, and the
        # return can then say how much of the base nobody priced for tax (#2281)
        sale_id = self._sell((2024, 12), 1, None)
        db = SessionLocal()
        try:
            row = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one()
            self.assertIsNone(row.tax_rate_pct, "a sale with no rate sent stores no rate")
            self.assertEqual(0.0, float(row.tax_amount or 0), "and it carries no tax")
        finally:
            db.close()
        body = self._report((2024, 12))
        self.assertEqual(1, body["lines_without_rate"], body)
        self.assertEqual(100.0, body["lines_without_rate_net"], body)

    def test_a_line_sold_at_an_explicit_zero_keeps_its_zero(self):
        sale_id = self._sell((2025, 1), 1, 0)
        db = SessionLocal()
        try:
            row = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).one()
            self.assertEqual(0.0, float(row.tax_rate_pct), "an explicit zero is a real rate, not a missing one")
        finally:
            db.close()
        body = self._report((2025, 1))
        self.assertEqual(0, body["lines_without_rate"], body)
        self.assertEqual(0.0, body["lines_without_rate_net"], body)

    def test_a_shop_with_a_rate_charges_it_when_the_sale_states_none(self):
        # Leaving the field out is not a wrong number: the shop's rate applies and is what the line records. A sale
        # that states a rate the shop does not charge is the refusal (test_sale_tax_rate_contract.py, branch 3).
        db = SessionLocal()
        try:
            db.merge(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        try:
            body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000.0,
                    "items": [{"medicine_id": self.med_id, "quantity": 1}]}
            r = self.c.post("/api/sales", headers=self.h, json=body)
            self.assertEqual(200, r.status_code, r.text)
            sale = r.json()
            self.assertAlmostEqual(114.00, sale["total_amount"], places=2)
            db = SessionLocal()
            try:
                line = db.query(SaleItem).filter(SaleItem.sale_id == sale["id"]).one()
                self.assertEqual(Decimal("14"), Decimal(str(line.tax_rate_pct)))
            finally:
                db.close()
        finally:
            db = SessionLocal()
            try:
                db.merge(SystemSetting(key="tax_rate", value="0"))
                db.commit()
            finally:
                db.close()

    def test_the_till_body_at_the_shop_rate_stores_the_rate_it_showed(self):
        # the exact body the POS screen sends: a shop at 14% must store 14 on the line, 14 of tax on a 100.00 sale,
        # and 114.00 in total - the stored figure has to equal what the customer was shown and paid (#2281)
        db = SessionLocal()
        try:
            db.merge(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        try:
            body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 114.0, "tax_rate": 14,
                    "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]}
            r = self.c.post("/api/sales", headers=self.h, json=body)
            self.assertEqual(200, r.status_code, r.text)
            sale = r.json()
            self.assertEqual(14.0, float(sale["tax_amount"]), sale)
            self.assertEqual(114.0, float(sale["total_amount"]), sale)
            db = SessionLocal()
            try:
                row = db.query(SaleItem).filter(SaleItem.sale_id == sale["id"]).one()
                self.assertEqual(14.0, float(row.tax_rate_pct), "the line stores the rate the till showed")
                self.assertEqual(14.0, float(row.tax_amount), "and the tax that goes with it")
            finally:
                db.close()
        finally:
            db = SessionLocal()
            try:
                db.merge(SystemSetting(key="tax_rate", value="0"))
                db.commit()
            finally:
                db.close()

    def test_a_shop_with_no_rate_sells_at_zero_without_a_refusal(self):
        # a pharmacy that is not registered: the till states a zero, the sale goes through, and nothing is charged
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100.0, "tax_rate": 0,
                "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]}
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(200, r.status_code, r.text)
        sale = r.json()
        self.assertEqual(0.0, float(sale["tax_amount"]), sale)
        self.assertEqual(100.0, float(sale["total_amount"]), sale)
        db = SessionLocal()
        try:
            row = db.query(SaleItem).filter(SaleItem.sale_id == sale["id"]).one()
            self.assertEqual(0.0, float(row.tax_rate_pct), "a stated zero is a real rate, stored as zero")
        finally:
            db.close()

    def test_a_month_whose_lines_all_carry_a_rate_sends_nothing_to_explain(self):
        self._sell((2024, 10), 2, 14)
        self._sell((2024, 10), 1, 14)
        body = self._report((2024, 10))
        self.assertEqual(0, body["lines_without_rate"], body)
        self.assertEqual(0.0, body["lines_without_rate_net"], body)


if __name__ == "__main__":
    unittest.main()
