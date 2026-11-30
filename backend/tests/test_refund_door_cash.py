"""Whole-invoice refund of a pay-at-the-door delivery: the drawer gives back only what the driver remitted, and a
short collection (which became the customer's debt) is cancelled. Isolated temporary SQLite database."""
import unittest

from test_delivery_cash import DeliveryCashTests as Base
from app.core.database import SessionLocal
from app.models import Customer


class RefundDoorCashTests(Base):
    def debt(self):
        db = SessionLocal()
        try:
            return float(db.get(Customer, self.customer_id).debt_balance or 0)
        finally:
            db.close()

    def delivered(self, remit_amount, collected):
        sale = self.order(customer=True)
        sid, total = sale.json()["id"], float(sale.json()["total_amount"])
        self.post(sid, "start")
        self.assertEqual(200, self.post(sid, "deliver", collected_amount=collected(total)).status_code)
        if remit_amount:
            self.assertEqual(200, self.post(sid, "remit", amount=remit_amount(total)).status_code)
        return sid, total

    def test_full_collection_refund_returns_drawer_to_start(self):
        before = self.expected_cash()
        sid, _ = self.delivered(lambda t: t, lambda t: t)
        self.assertEqual(200, self.c.post(f"/api/sales/{sid}/refund", headers=self.h["admin"]).status_code)
        self.assertAlmostEqual(before, self.expected_cash(), places=2)

    def test_short_collection_refund_returns_only_remitted_cash_and_cancels_debt(self):
        before = self.expected_cash()
        sid, total = self.delivered(lambda t: round(t - 10, 2), lambda t: round(t - 10, 2))
        self.assertAlmostEqual(10.0, self.debt(), places=2)
        self.assertEqual(200, self.c.post(f"/api/sales/{sid}/refund", headers=self.h["admin"]).status_code)
        self.assertAlmostEqual(before, self.expected_cash(), places=2)
        self.assertAlmostEqual(0.0, self.debt(), places=2)

    def test_refund_before_delivery_takes_no_cash_from_the_drawer(self):
        before = self.expected_cash()
        sale = self.order(customer=True)
        r = self.c.post(f"/api/sales/{sale.json()['id']}/refund", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(before, self.expected_cash(), places=2)


del Base
if __name__ == "__main__":
    unittest.main()
