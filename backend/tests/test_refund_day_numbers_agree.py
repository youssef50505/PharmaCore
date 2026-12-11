"""One invoice paid back in two instalments: every surface that reports refunds says the same numbers, on the same days.

The rule lives in `docs/accounting-rules.md` and in one home, `app/shared/refund_days.py`: a refund counts on the day
the money went back, and an invoice settled through returns is booked per return on each return's own day instead of
as one whole refund. The surfaces that read it are the day book (`accounting.sale_effects`, which the ledger, the
money ties and the owner's card all read), the per-cashier books (`accounting.cashier_effects`, which employee
performance and the per-cashier card read), the refunds report (`reports_refunds`) and the customer books
(`reports_customer_books`).

#2176's remaining sites are copies of that rule in other modules, and the way a copy goes wrong is that one surface
drifts while the rest stay right - which is what #2175 found on the owner's card, where an invoice paid back in two
instalments showed as one whole refund on the sale day. This file pins the numbers of every surface on the same
invoices, so a drift shows up here as a failing number instead of as a report that disagrees with the books months
later.

Three invoices, because the rule has two halves and a guard that only ever fires proves nothing:

    A  228.00 sold four days ago, paid back in two instalments of 114.00: yesterday and today
    B  100.00 sold two days ago and kept - the healthy case every surface stays silent about
    C  114.00 sold five days ago, refunded in full with a REFUND stock movement three days ago - the whole-invoice
       half of the rule, where the refund day is not the sale day
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refday_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import (Branch, Customer, Medicine, Sale, SaleItem, SaleReturn,  # noqa: E402
                        SaleReturnItem, StockMovement, User)
from app.modules.analytics.owner_kpi_service import owner_kpi  # noqa: E402
from app.modules.analytics.reports_customer_books import (_customer_sale_books,  # noqa: E402
                                                          _subtract_return_refunds,
                                                          _subtract_whole_invoice_refunds)
from app.modules.analytics.reports_refunds import (_refund_window, _refunded_invoice_items,  # noqa: E402
                                                       _returned_items)
from app.modules.analytics.reports_schemas import _Scope  # noqa: E402
from app.modules.finance.accounting import cashier_effects, sale_effects  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RefundDayNumbersAgreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            db.commit()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            # the fixture writes its lines in boxes: keep the pack at 1 so a box is one unit and the numbers below are
            # the refund's, not the pack's
            med.strips_per_box, med.tablets_per_strip = 1, 1
            noon = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
            cls.today = noon.date()
            cls.yesterday = (noon - timedelta(days=1)).date()
            cls.whole_refund_day = (noon - timedelta(days=3)).date()
            cls.lo = datetime.combine(cls.today - timedelta(days=6), time.min)
            cls.hi = datetime.combine(cls.today + timedelta(days=1), time.min)

            def customer(name, phone):
                c = Customer(name_en=name, name_ar=name, phone=phone)
                db.add(c)
                db.flush()
                return c

            # A: paid back in two instalments, so the return half of the rule decides both days
            cust_a = customer("Two Instalments", "01000000101")
            a = Sale(invoice_number="RD-A", branch_id=br.id, cashier_id=admin.id, customer_id=cust_a.id,
                     subtotal=200.0, tax_amount=28.0, total_amount=228.0, total_cost=100.0, amount_paid=228.0,
                     payment_method="cash", status="refunded", created_at=noon - timedelta(days=4))
            db.add(a)
            db.flush()
            a_line = SaleItem(sale_id=a.id, medicine_id=med.id, medicine_name_en="Two Boxes", medicine_name_ar="علبتين",
                              quantity=2, unit_price=100, unit_cost=50, line_total=200, unit="box")
            db.add(a_line)
            db.flush()
            db.add_all([
                SaleReturn(sale_id=a.id, branch_id=br.id, user_id=admin.id, refund_amount=114.0, refund_method="cash",
                           created_at=noon - timedelta(days=1)),
                SaleReturn(sale_id=a.id, branch_id=br.id, user_id=admin.id, refund_amount=114.0, refund_method="cash",
                           created_at=noon),
            ])
            db.commit()
            for ret in db.query(SaleReturn).filter(SaleReturn.sale_id == a.id).all():
                db.add(SaleReturnItem(return_id=ret.id, sale_item_id=a_line.id, medicine_id=med.id, unit="box",
                                      quantity=1, amount=114.0))
            db.commit()

            # B: sold and kept - the healthy case no surface may invent a refund for
            cust_b = customer("Kept", "01000000102")
            db.add(Sale(invoice_number="RD-B", branch_id=br.id, cashier_id=admin.id, customer_id=cust_b.id,
                        subtotal=100.0, tax_amount=0.0, total_amount=100.0, total_cost=40.0, amount_paid=100.0,
                        payment_method="cash", status="completed", created_at=noon - timedelta(days=2)))

            # C: refunded in full three days after it was sold, with the REFUND movement that dates the refund
            cust_c = customer("Whole Refund", "01000000103")
            c = Sale(invoice_number="RD-C", branch_id=br.id, cashier_id=admin.id, customer_id=cust_c.id,
                     subtotal=100.0, tax_amount=14.0, total_amount=114.0, total_cost=50.0, amount_paid=114.0,
                     payment_method="cash", status="refunded", created_at=noon - timedelta(days=5))
            db.add(c)
            db.flush()
            c_line = SaleItem(sale_id=c.id, medicine_id=med.id, medicine_name_en="One Box", medicine_name_ar="علبة",
                              quantity=1, unit_price=100, unit_cost=50, line_total=100, unit="box")
            db.add(c_line)
            db.add(StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="refund", quantity_change=1,
                                 reference_type="REFUND", reference_id=c.id, created_at=noon - timedelta(days=3)))
            db.commit()

            # ids only: the ORM instances above belong to a session that is closed by the time a test runs
            cls.admin_id, cls.branch_id = admin.id, br.id
            cls.cust_a_id, cls.cust_b_id, cls.cust_c_id = cust_a.id, cust_b.id, cust_c.id
            cls.today_iso = cls.today.isoformat()
            cls.yesterday_iso = cls.yesterday.isoformat()
            cls.whole_refund_day_iso = cls.whole_refund_day.isoformat()
            cls.kept_day_iso = (noon - timedelta(days=2)).date().isoformat()  # the day B was sold and kept
            cls.whole_refund_day_start = datetime.combine(cls.whole_refund_day, time.min)
            cls.whole_refund_day_end = cls.whole_refund_day_start + timedelta(days=1)
            cls.sale_day = (noon - timedelta(days=5)).date()  # the day C was sold
            cls.sale_day_start = datetime.combine(cls.sale_day, time.min)
            cls.sale_day_end = cls.sale_day_start + timedelta(days=1)
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _refund_rows(self, db):
        return [r for r in sale_effects(db, self.lo, self.hi, self.branch_id, by_day=True) if r["sign"] < 0]

    def _books_for(self, db):
        books = _customer_sale_books(db, self.lo, self.hi, self.branch_id)
        _subtract_whole_invoice_refunds(db, books, self.lo, self.hi, self.branch_id)
        _subtract_return_refunds(db, books, self.lo, self.hi, self.branch_id)
        return books

    def _returned(self, db):
        scope = _Scope(self.branch_id, self.lo, self.hi)
        lo, hi = _refund_window(scope)
        return _returned_items(db, scope, lo, hi)

    def _whole_invoice_items(self, db):
        scope = _Scope(self.branch_id, self.lo, self.hi)
        lo, hi = _refund_window(scope)
        return _refunded_invoice_items(db, scope, lo, hi)

    def test_the_books_put_each_instalment_on_its_own_day_and_the_whole_refund_on_the_refund_day(self):
        db = SessionLocal()
        try:
            rows = {r["day"].isoformat(): r for r in self._refund_rows(db)}
        finally:
            db.close()
        self.assertEqual(sorted(rows), sorted([self.whole_refund_day_iso, self.yesterday_iso, self.today_iso]))
        self.assertEqual(float(rows[self.yesterday_iso]["total"]), 114.0)
        self.assertEqual(float(rows[self.today_iso]["total"]), 114.0)
        # C is refunded in full, and its refund day is not its sale day: the books must not fall back to the sale
        self.assertEqual(float(rows[self.whole_refund_day_iso]["total"]), 114.0)
        self.assertEqual([r["count"] for r in rows.values()], [1, 1, 1])

    def test_the_owner_card_reads_the_books_for_today(self):
        db = SessionLocal()
        try:
            card = owner_kpi(db, self.branch_id, db.query(User).filter(User.id == self.admin_id).first())
        finally:
            db.close()
        # only today's instalment left the drawer today; 228.00 is the whole invoice, which is the #2175 defect
        self.assertEqual(card["refunds"]["today_amount"], 114.0)
        self.assertEqual(card["refunds"]["today_count"], 1)
        self.assertEqual(card["refunds"]["week_count"], 3)  # two instalments and C's whole refund

    def test_the_per_cashier_books_keep_what_stayed(self):
        db = SessionLocal()
        try:
            eff = cashier_effects(db, self.lo, self.hi, self.branch_id)
        finally:
            db.close()
        # 228.00 + 114.00 sold and paid back in full, plus the 100.00 invoice nobody refunded
        self.assertAlmostEqual(float(eff[self.admin_id]["total"]), 100.0, places=2)

    def test_the_refunds_report_shows_each_instalment_and_the_whole_refund_net_of_their_tax(self):
        db = SessionLocal()
        try:
            rows = self._returned(db)
        finally:
            db.close()
        revenues = sorted(float(r["revenue"]) for r in rows)
        self.assertEqual(len(rows), 2)                     # A's two instalments, one line each
        self.assertEqual(revenues, [100.0, 100.0])         # 114.00 back each, less the 14 tax inside it
        self.assertEqual(sorted(int(r["qty"]) for r in rows), [1, 1])
        db = SessionLocal()
        try:
            whole = self._whole_invoice_items(db)
        finally:
            db.close()
        # C is the whole-invoice path: one line back, 100.00 net of the 14 tax, on its refund day and not its sale day
        self.assertEqual(len(whole), 1)
        self.assertEqual(float(whole[0]["revenue"]), 100.0)
        self.assertEqual(int(whole[0]["qty"]), 1)

    def test_the_whole_refund_is_in_the_refund_day_window_and_not_the_sale_day_window(self):
        """The window a report asks for comes from the home, so this is where a drift in the home shows up: C has to
        be inside a window that covers only its refund day, and outside one that covers only its sale day."""
        db = SessionLocal()
        try:
            refund_day_only = _Scope(self.branch_id, self.whole_refund_day_start, self.whole_refund_day_end)
            sale_day_only = _Scope(self.branch_id, self.sale_day_start, self.sale_day_end)
            in_refund_day = _refunded_invoice_items(db, refund_day_only, *_refund_window(refund_day_only))
            in_sale_day = _refunded_invoice_items(db, sale_day_only, *_refund_window(sale_day_only))
        finally:
            db.close()
        self.assertEqual(len(in_refund_day), 1)  # C, on the day the money went back
        self.assertEqual(len(in_sale_day), 0)    # and not on the day it was sold

    def test_the_customer_books_net_each_invoice_to_nothing_and_leave_the_kept_one_alone(self):
        db = SessionLocal()
        try:
            books = self._books_for(db)
        finally:
            db.close()
        a = books[self.cust_a_id]
        self.assertEqual(a["invoices"], 1)
        self.assertEqual(a["refunded_invoices"], 0)                  # settled through returns, not a whole refund
        self.assertAlmostEqual(float(a["revenue"]), 0.0, places=2)   # 200 net sold, 100 net back twice
        c = books[self.cust_c_id]
        self.assertEqual(c["refunded_invoices"], 1)                  # C is a whole-invoice refund
        self.assertAlmostEqual(float(c["revenue"]), 0.0, places=2)   # 100 net sold, 100 net back
        b = books[self.cust_b_id]
        self.assertAlmostEqual(float(b["revenue"]), 100.0, places=2)  # the kept invoice is untouched
        self.assertEqual(b["refunded_invoices"], 0)

    def test_an_invoice_nobody_refunded_leaves_every_surface_silent(self):
        """The healthy case: B was sold and kept, so no surface may show a refund for it."""
        db = SessionLocal()
        try:
            refund_days = {r["day"].isoformat() for r in self._refund_rows(db)}
            rows = self._returned(db)
        finally:
            db.close()
        self.assertEqual(refund_days, {self.whole_refund_day_iso, self.yesterday_iso, self.today_iso})
        self.assertNotIn(self.kept_day_iso, refund_days)      # the day B was sold is not a refund day
        self.assertEqual(len(rows), 2)                        # A's two instalments; B contributes nothing
        self.assertEqual(sorted(int(r["qty"]) for r in rows), [1, 1])


if __name__ == "__main__":
    unittest.main()
