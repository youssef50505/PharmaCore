"""A dated customer statement talks about its period.

The repro: a customer owes 114.00 on 2/12 and pays 40.00 on 5/12. The statement for 27/11-2/12 printed
"Balance due 74.00" - a paper about a period that ended before the payment arrived, contradicting its own
lines, and the party reading it has no way to tell a payment from a bookkeeping error. The closing row is now
the statement's own closing balance, and what happened after the period is named below the table.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cust_period_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'period.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Customer, CustomerPayment, Sale, User  # noqa: E402
from app.modules.customers.account_service import (  # noqa: E402
    statement,
    statement_document_footer,
    statement_document_rows,
    statement_document_subtitle,
)
from app.modules.platform.seed import seed_database  # noqa: E402

BEFORE_THE_PAYMENT = ("2026-11-27", "2026-12-02")
COVERING_BOTH = ("2026-11-27", "2026-12-31")


class StatementPeriodTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            cust = Customer(name_en="Period Debtor", name_ar="مدين الفترة", phone="01200140099",
                            address="12 Nile Street", debt_balance=74.0)
            db.add(cust)
            db.flush()
            db.add(Sale(invoice_number="INV-PERIOD-0001", branch_id=1, cashier_id=admin.id, customer_id=cust.id,
                        subtotal=114.0, discount_amount=0.0, tax_amount=0.0, total_amount=114.0, amount_paid=0.0,
                        payment_method="credit", status="completed", created_at=datetime(2026, 11, 27, 10, 0)))
            db.add(CustomerPayment(customer_id=cust.id, branch_id=1, user_id=admin.id, amount=40.0, method="cash",
                                   created_at=datetime(2026, 12, 5, 9, 0)))
            db.commit()
            cls.customer_id, cls.admin_id = cust.id, admin.id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def body(self, window):
        db = SessionLocal()
        try:
            admin = db.get(User, self.admin_id)
            return statement(db, self.customer_id, window[0], window[1], admin)
        finally:
            db.close()

    def test_the_period_closing_is_the_period_figure_not_the_balance_today(self):
        data = self.body(BEFORE_THE_PAYMENT)
        self.assertEqual(data["closing_balance"], 114.0, data)
        self.assertEqual(data["current_debt_balance"], 74.0, data)

    def test_the_paper_prints_the_same_closing_the_json_reports(self):
        """The one-line test that keeps this from drifting: same window, json_closing == paper_closing."""
        data = self.body(BEFORE_THE_PAYMENT)
        rows = statement_document_rows(data, "en")
        self.assertEqual(rows[-1][-1], f"{data['closing_balance']:.2f}")
        self.assertEqual(rows[-1][-1], "114.00")

    def test_the_balance_today_is_a_named_line_below_the_table(self):
        data = self.body(BEFORE_THE_PAYMENT)
        self.assertEqual(statement_document_footer(data, "en"),
                         ["movements after the period (credit): 40.00", "Current balance as of today: 74.00"])
        # and it is not a row of the period: the table still ends at the period's closing figure
        self.assertEqual(statement_document_rows(data, "en")[-1][-1], "114.00")

    def test_a_window_that_covers_the_payment_closes_at_todays_figure(self):
        data = self.body(COVERING_BOTH)
        self.assertEqual(statement_document_rows(data, "en")[-1][-1], "74.00")
        self.assertEqual(statement_document_footer(data, "en"), ["Current balance as of today: 74.00"])

    def test_the_arabic_footer_carries_no_ascii_digit(self):
        footer = statement_document_footer(self.body(BEFORE_THE_PAYMENT), "ar")
        flat = " ".join(footer)
        self.assertFalse([c for c in flat if c in "0123456789"], flat)
        self.assertIn("٤٠٫٠٠", flat)
        self.assertIn("٧٤٫٠٠", flat)

    def test_the_unexplained_part_is_its_own_line_not_glued_to_the_payment(self):
        """One line saying "movements after the period, or unexplained" cannot be read: 40 of a payment and 40 of a
        bookkeeping error look the same, and the second is the one that needs a phone call."""
        data = dict(self.body(BEFORE_THE_PAYMENT), current_debt_balance=84.0, unreconciled=10.0)
        footer = statement_document_footer(data, "en")
        self.assertIn("difference not explained: 10.00", footer)
        self.assertIn("movements after the period (credit): 40.00", footer)
        self.assertEqual(footer[-1], "Current balance as of today: 84.00")

    def test_a_dated_statement_does_not_say_the_unexplained_part_twice(self):
        data = dict(self.body(BEFORE_THE_PAYMENT), current_debt_balance=84.0, unreconciled=10.0)
        self.assertNotIn("no recorded movement explains", statement_document_subtitle(data, "en"))
        undated = dict(data, **{"from": None, "to": None})
        self.assertIn("no recorded movement explains", statement_document_subtitle(undated, "en"))


if __name__ == "__main__":
    unittest.main()
