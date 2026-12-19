"""The delivery and insurance refusals speak Arabic, and say what to do next.

The pay-at-the-door model, the driver's remittance and the insured invoice: each of these refuses in a sentence the
cashier or the owner reads at the till, and each answered English only. Each now answers Arabic first, names the way
out (record the driver's handover, mark the delivery delivered, pick cash, use a return, add a customer, cancel the
delivery), and keeps the server's English after it in brackets (#1537's shape).

Rides on the delivery-cash harness so the orders here are real orders, not hand-built rows. Isolated temporary SQLite
database, one per module.
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_delivery_cash as base  # noqa: E402  (sets its own temporary database before the app is imported)

from app.core.database import SessionLocal  # noqa: E402
from app.models import InsuranceCompany, SaleClaim  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")


class DeliveryRefusalsSpeakArabic(base.DeliveryCashTests):
    def assert_arabic(self, r, code, next_word):
        body = r.json()
        self.assertEqual(body.get("code"), code, body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn(next_word, detail, f"the sentence has to say what to do next ({next_word}): {detail}")
        return detail

    def sale(self, **overrides):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": self.med_id, "quantity": 1}]}
        body.update(overrides)
        return self.c.post("/api/sales", headers=self.h["admin"], json=body)

    # --- the driver's money ----------------------------------------------------------

    def test_refunding_a_door_order_the_driver_still_holds_says_to_record_the_handover(self):
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        self.assertEqual(200, self.post(sale_id, "deliver", collected_amount=total).status_code)
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"])
        detail = self.assert_arabic(r, "delivery_cash_not_remitted", "سجّل توريد")
        self.assertIn("The driver still holds this delivery's cash", detail, f"the English is kept: {detail}")

    def test_refunding_goods_that_are_with_the_driver_says_to_mark_the_delivery_first(self):
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"])
        detail = self.assert_arabic(r, "delivery_in_progress", "علّم التسليم")
        self.assertIn("The goods are out with the driver", detail, f"the English is kept: {detail}")

    def test_remitting_on_an_order_paid_at_the_till_says_there_is_nothing_to_hand_over(self):
        sale = self.order(collect_at_door=False)
        sale_id = sale.json()["id"]
        r = self.post(sale_id, "remit", amount=10)
        detail = self.assert_arabic(r, "delivery_no_cash_due", "راجع الفاتورة")
        self.assertIn("was taken at the register", detail, f"the English is kept: {detail}")

    def test_remitting_before_the_delivery_is_marked_says_to_mark_it(self):
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        r = self.post(sale_id, "remit", amount=total)
        detail = self.assert_arabic(r, "delivery_not_delivered", "علّم التسليم تم")
        self.assertIn("after the delivery is marked delivered", detail, f"the English is kept: {detail}")

    def test_a_short_collection_with_no_customer_says_to_add_one(self):
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        r = self.post(sale_id, "deliver", collected_amount=round(total - 10, 2))
        detail = self.assert_arabic(r, "delivery_shortfall_needs_customer", "ضيف عميل")
        self.assertIn("no customer to carry the difference", detail, f"the English is kept: {detail}")

    def test_delivering_an_invoice_that_was_already_refunded_says_to_cancel_the_delivery(self):
        sale = self.order(collect_at_door=False)
        sale_id = sale.json()["id"]
        self.assertEqual(200, self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"]).status_code)
        r = self.post(sale_id, "start")
        detail = self.assert_arabic(r, "delivery_sale_not_active", "الغِ التوصيل")
        self.assertIn("nothing left to deliver", detail, f"the English is kept: {detail}")

    # --- cash at the door ------------------------------------------------------------

    def test_cash_at_the_door_on_a_walk_in_says_to_change_the_order_type(self):
        r = self.sale(order_type="walkin", collect_at_door=True, amount_paid=0)
        detail = self.assert_arabic(r, "collect_at_door_not_delivery", "غيّر نوع الطلب")
        self.assertIn("only applies to a delivery order", detail, f"the English is kept: {detail}")

    def test_cash_at_the_door_with_a_card_says_to_pick_cash(self):
        r = self.sale(order_type="delivery", driver_id=self.driver_id, customer_address="12 Nile St",
                      collect_at_door=True, payment_method="card", amount_paid=0)
        detail = self.assert_arabic(r, "collect_at_door_needs_cash", "اختار كاش")
        self.assertIn("cash only", detail, f"the English is kept: {detail}")

    def test_an_insured_sale_at_the_door_says_to_collect_at_the_register(self):
        r = self.sale(order_type="delivery", driver_id=self.driver_id, customer_address="12 Nile St",
                      collect_at_door=True, amount_paid=0, insurance_policy_id=999)
        detail = self.assert_arabic(r, "insurance_not_at_door", "حصّل في الكاشير")
        self.assertIn("cannot be collected at the door", detail, f"the English is kept: {detail}")

    def test_an_insured_credit_sale_says_to_pick_another_method(self):
        r = self.sale(payment_method="credit", customer_id=self.customer_id, insurance_policy_id=999)
        detail = self.assert_arabic(r, "insurance_credit_unsupported", "اختار طريقة دفع تانية")
        self.assertIn("cannot also be a credit sale", detail, f"the English is kept: {detail}")

    def test_refunding_an_insured_invoice_says_to_use_a_return(self):
        sale = self.sale()
        sale_id = sale.json()["id"]
        with SessionLocal() as db:
            company = db.query(InsuranceCompany).first()
            if company is None:  # the demo seed carries no insurer; this test only needs a claim row to exist
                company = InsuranceCompany(name_en="Test Insurer", kind="insurer", default_coverage_pct=50)
                db.add(company)
                db.flush()
            db.add(SaleClaim(sale_id=sale_id, company_id=company.id, coverage_pct=50,
                             company_share=0, customer_share=0))
            db.commit()
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"])
        detail = self.assert_arabic(r, "insured_sale_use_returns", "اعمل مرتجع")
        self.assertIn("billed to an insurer", detail, f"the English is kept: {detail}")


# the inherited delivery tests run in their own module
for _name in [n for n in dir(base.DeliveryCashTests) if n.startswith("test_") and n not in DeliveryRefusalsSpeakArabic.__dict__]:
    setattr(DeliveryRefusalsSpeakArabic, _name, None)


if __name__ == "__main__":
    unittest.main()
