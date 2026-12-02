"""Pay-at-the-door deliveries: the invoice is not drawer cash until the driver hands the money over.

Owner answer relayed through the main agent (30 Nov 2026): the driver collects the cash at the door. The sale therefore takes nothing at the
till, the drawer's expected cash does not move when the order is delivered, and the money enters a drawer only
through a remittance. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_cash_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dcash.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402
from support import login_headers  # noqa: E402


class DeliveryCashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            self.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            drv = User(username="drvc", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            driver = Driver(name="drvc", phone="01000000099", user_id=drv.id, is_active=True)
            db.add(driver)
            customer = Customer(name_en="Door payer", name_ar="دافع", phone="01000000055", address="12 Nile St")
            db.add(customer)
            db.commit()
            self.driver_id = driver.id
            self.customer_id = customer.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)
        self.shift_id = opened.json()["id"]

    def expected_cash(self):
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == self.shift_id).first()
            return float(shift_figures(db, shift)["expected_cash"])
        finally:
            db.close()

    def debt(self):
        db = SessionLocal()
        try:
            return float(db.get(Customer, self.customer_id).debt_balance)
        finally:
            db.close()

    def order(self, collect_at_door=True, customer=False):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0 if collect_at_door else 100000,
                "order_type": "delivery", "driver_id": self.driver_id, "customer_address": "12 Nile St",
                "items": [{"medicine_id": self.med_id, "quantity": 2}]}
        if collect_at_door:
            body["collect_at_door"] = True
        if customer:
            body["customer_id"] = self.customer_id
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(200, r.status_code, r.text)
        return r

    def post(self, sale_id, action, **body):
        return self.c.post(f"/api/sales/{sale_id}/delivery/{action}", headers=self.h["admin"], json=body)

    def test_a_pay_at_the_door_order_takes_no_cash_at_the_till(self):
        before = self.expected_cash()
        sale = self.order()
        self.assertEqual(200, sale.status_code, sale.text)
        self.assertEqual(0, sale.json()["amount_paid"])
        self.assertTrue(sale.json()["cash_at_door"])
        self.assertAlmostEqual(before, self.expected_cash(), places=2)

    def test_the_money_enters_the_drawer_only_when_the_driver_hands_it_over(self):
        before = self.expected_cash()
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        delivered = self.post(sale_id, "deliver", collected_amount=total)
        self.assertEqual(200, delivered.status_code, delivered.text)
        self.assertAlmostEqual(total, float(delivered.json()["delivery_unremitted"]), places=2)
        self.assertAlmostEqual(before, self.expected_cash(), places=2)  # delivered, still not in the drawer

        half = round(total / 2, 2)
        first = self.post(sale_id, "remit", amount=half)
        self.assertEqual(200, first.status_code, first.text)
        self.assertAlmostEqual(before + half, self.expected_cash(), places=2)
        rest = self.post(sale_id, "remit", amount=round(total - half, 2))
        self.assertEqual(200, rest.status_code, rest.text)
        self.assertAlmostEqual(before + total, self.expected_cash(), places=2)
        self.assertAlmostEqual(0.0, float(rest.json()["delivery_unremitted"]), places=2)

    def test_a_refunded_or_fully_returned_door_order_cannot_go_out_or_be_delivered(self):
        # refunded while still waiting for a driver
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        refund = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"], json={"reason": "customer changed mind"})
        self.assertEqual(200, refund.status_code, refund.text)
        out = self.post(sale_id, "start")
        self.assertEqual(409, out.status_code, out.text)
        self.assertEqual("delivery_sale_not_active", out.json()["code"])
        self.assertEqual(200, self.post(sale_id, "cancel").status_code)
        # every item returned while the order waited, then the driver goes out and "delivers" with nothing collected
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        item = sale.json()["items"][0]
        ret = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h["admin"],
                          json={"items": [{"sale_item_id": item["id"], "quantity": item["quantity"]}]})
        self.assertEqual(200, ret.status_code, ret.text)
        debt_before = self.debt()
        out = self.post(sale_id, "start")
        self.assertEqual(409, out.status_code, out.text)
        self.assertEqual("delivery_sale_not_active", out.json()["code"])
        self.assertAlmostEqual(debt_before, self.debt(), places=2)

    def test_a_part_returned_door_order_only_owes_the_rest_at_the_door(self):
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        item = sale.json()["items"][0]
        ret = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h["admin"],
                          json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(200, ret.status_code, ret.text)
        rest = round(total - float(ret.json().get("refund_total", ret.json().get("total_refund", total / 2))), 2)
        self.assertAlmostEqual(total / 2, rest, places=2)
        before = self.expected_cash()
        self.post(sale_id, "start")
        delivered = self.post(sale_id, "deliver", collected_amount=rest)
        self.assertEqual(200, delivered.status_code, delivered.text)
        # the driver brought exactly what was still owed: no debt appears
        self.assertAlmostEqual(0.0, self.debt(), places=2)
        self.assertAlmostEqual(rest, float(delivered.json()["delivery_unremitted"]), places=2)
        self.assertEqual(200, self.post(sale_id, "remit", amount=rest).status_code)
        self.assertAlmostEqual(before + rest, self.expected_cash(), places=2)

    def test_handing_over_more_than_the_driver_collected_is_refused(self):
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        self.post(sale_id, "deliver", collected_amount=total)
        over = self.post(sale_id, "remit", amount=round(total + 1, 2))
        self.assertEqual(409, over.status_code, over.text)
        self.assertEqual("remittance_exceeds_collected", over.json()["code"])

    def test_cash_is_taken_after_the_delivery_and_only_for_a_door_order(self):
        sale = self.order()
        sale_id = sale.json()["id"]
        early = self.post(sale_id, "remit", amount=10)
        self.assertEqual(409, early.status_code, early.text)
        self.assertEqual("delivery_not_delivered", early.json()["code"])
        paid_at_till = self.order(collect_at_door=False)
        self.assertEqual(200, paid_at_till.status_code, paid_at_till.text)
        self.post(paid_at_till.json()["id"], "start")
        self.post(paid_at_till.json()["id"], "deliver")
        nothing = self.post(paid_at_till.json()["id"], "remit", amount=10)
        self.assertEqual(400, nothing.status_code, nothing.text)
        self.assertEqual("delivery_no_cash_due", nothing.json()["code"])

    def test_a_pickup_sale_cannot_collect_at_the_door(self):
        r = self.c.post("/api/sales", headers=self.h["admin"],
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 0, "collect_at_door": True,
                              "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("collect_at_door_not_delivery", r.json()["code"])

    def test_no_refund_while_the_driver_still_holds_the_cash(self):
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        self.post(sale_id, "deliver", collected_amount=total)
        blocked = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"])
        self.assertEqual(409, blocked.status_code, blocked.text)
        self.assertEqual("delivery_cash_not_remitted", blocked.json()["code"])
        self.assertEqual(200, self.post(sale_id, "remit", amount=total).status_code)
        self.assertEqual(200, self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"]).status_code)

    def test_a_short_collection_at_the_door_becomes_the_customers_debt(self):
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        short = round(total - 10, 2)
        delivered = self.post(sale_id, "deliver", collected_amount=short)
        self.assertEqual(200, delivered.status_code, delivered.text)
        db = SessionLocal()
        try:
            debt = float(db.query(Customer).filter(Customer.id == self.customer_id).first().debt_balance or 0)
        finally:
            db.close()
        self.assertAlmostEqual(10.0, debt, places=2)  # the money the customer did not hand over is not lost
        self.assertAlmostEqual(short, float(delivered.json()["delivery_unremitted"]), places=2)

    def test_a_short_collection_without_a_customer_is_refused(self):
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        refused = self.post(sale_id, "deliver", collected_amount=round(total - 10, 2))
        self.assertEqual(409, refused.status_code, refused.text)
        self.assertEqual("delivery_shortfall_needs_customer", refused.json()["code"])
        # the full amount still goes through
        self.assertEqual(200, self.post(sale_id, "deliver", collected_amount=total).status_code)

    def test_a_delivered_order_stays_on_the_queue_until_the_cash_is_handed_over(self):
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        self.post(sale_id, "deliver", collected_amount=total)

        def queue():
            r = self.c.get("/api/delivery/queue", headers=self.h["admin"], params={"branch_id": 1})
            self.assertEqual(200, r.status_code, r.text)
            return {row["id"]: row for row in r.json()}

        rows = queue()
        self.assertIn(sale_id, rows)  # delivered, but the driver still owes the cash
        self.assertEqual("delivered", rows[sale_id]["delivery_status"])
        self.assertAlmostEqual(total, float(rows[sale_id]["delivery_unremitted"]), places=2)
        self.assertEqual(200, self.post(sale_id, "remit", amount=total).status_code)
        self.assertNotIn(sale_id, queue())  # handed over: nothing left to collect

    def test_a_register_paid_delivery_leaves_the_queue_when_delivered(self):
        sale = self.order(collect_at_door=False)
        sale_id = sale.json()["id"]
        self.post(sale_id, "start")
        self.post(sale_id, "deliver")
        rows = self.c.get("/api/delivery/queue", headers=self.h["admin"], params={"branch_id": 1}).json()
        self.assertNotIn(sale_id, {row["id"] for row in rows})

    def test_a_retried_handover_is_not_taken_twice(self):
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        self.post(sale_id, "deliver", collected_amount=total)
        headers = {**self.h["admin"], "Idempotency-Key": "remit-1"}
        first = self.c.post(f"/api/sales/{sale_id}/delivery/remit", headers=headers, json={"amount": total})
        self.assertEqual(200, first.status_code, first.text)
        again = self.c.post(f"/api/sales/{sale_id}/delivery/remit", headers=headers, json={"amount": total})
        self.assertEqual(200, again.status_code, again.text)
        self.assertAlmostEqual(float(first.json()["delivery_remitted"]), float(again.json()["delivery_remitted"]), places=2)
        db = SessionLocal()
        try:
            from app.models import DeliveryRemittance
            self.assertEqual(1, db.query(DeliveryRemittance).filter(DeliveryRemittance.sale_id == sale_id).count())
            points = db.query(Customer).filter(Customer.id == self.customer_id).first().loyalty_points
            self.assertEqual(int(total // 20), int(points or 0))  # points follow the money actually paid
        finally:
            db.close()

    def test_returning_a_failed_door_order_releases_the_driver_custody_and_touches_no_debt(self):
        db = SessionLocal()
        try:
            db.query(Customer).filter(Customer.id == self.customer_id).update({"debt_balance": 50})
            db.commit()
        finally:
            db.close()
        before = self.expected_cash()
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        self.assertEqual(200, self.post(sale_id, "fail", note="no answer").status_code)
        db = SessionLocal()
        try:
            from app.models import SaleItem
            item = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).first()
            item_id, qty = item.id, item.quantity
        finally:
            db.close()
        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h["admin"], json={"items": [{"sale_item_id": item_id, "quantity": qty}], "reason": "failed"})
        self.assertEqual(200, r.status_code, r.text)
        db = SessionLocal()
        try:
            self.assertAlmostEqual(50.0, float(db.query(Customer).filter(Customer.id == self.customer_id).first().debt_balance), places=2)  # unrelated debt untouched
        finally:
            db.close()
        self.assertAlmostEqual(before, self.expected_cash(), places=2)  # nothing was collected, the drawer pays nothing back
        from app.core import clock  # the conftest freezes the business clock; date.today() would query an empty window
        day = clock.today().isoformat()
        journal = self.c.get("/api/ledger/journal", params={"date_from": day, "date_to": day}, headers=self.h["admin"])
        self.assertEqual(200, journal.status_code, journal.text)
        net = {}
        for e in journal.json()["entries"]:
            for l in e["lines"]:
                net[l["account"]] = net.get(l["account"], 0) + l["debit"] - l["credit"]
        self.assertAlmostEqual(0.0, net.get("1050", 0), places=2)  # the sale put it in custody, the return takes it out
        self.assertAlmostEqual(0.0, net.get("1100", 0), places=2)
    def refund_entries(self, day):
        j = self.c.get("/api/ledger/journal", params={"date_from": day, "date_to": day}, headers=self.h["admin"])
        self.assertEqual(200, j.status_code, j.text)
        return [e for e in j.json()["entries"] if e["source"] == "refunds"]

    def test_a_delivered_short_return_cancels_the_debt_first_and_the_rest_is_drawer_cash(self):
        """Delivered short, then fully remitted: a return cancels the customer's debt (1100) first and the
        rest comes out of the drawer (1000) - never out of the driver's custody, which is empty by then."""
        from app.core import clock  # the conftest freezes the business clock; date.today() would miss the window
        from app.models import SaleItem
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        short = round(total / 4, 2)
        collected = round(total - short, 2)
        self.assertEqual(200, self.post(sale_id, "start").status_code)
        self.assertEqual(200, self.post(sale_id, "deliver", collected_amount=collected).status_code)
        db = SessionLocal()
        try:
            self.assertAlmostEqual(short, float(db.query(Customer).filter(Customer.id == self.customer_id).first().debt_balance), places=2)
            item_id = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).first().id
        finally:
            db.close()
        self.assertEqual(200, self.post(sale_id, "remit", amount=collected).status_code)
        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h["admin"], json={"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "damaged"})
        self.assertEqual(200, r.status_code, r.text)
        db = SessionLocal()
        try:
            self.assertAlmostEqual(0.0, float(db.query(Customer).filter(Customer.id == self.customer_id).first().debt_balance), places=2)  # debt cancelled by the return
        finally:
            db.close()
        refunds = self.refund_entries(clock.today().isoformat())
        self.assertEqual(1, len(refunds))
        lines = {l["account"]: l for l in refunds[0]["lines"]}
        half = round(total / 2, 2)
        self.assertAlmostEqual(short, float(lines["1100"]["credit"]), places=2)  # the cancelled debt
        self.assertAlmostEqual(round(half - short, 2), float(lines["1000"]["credit"]), places=2)  # the rest is drawer cash
        self.assertNotIn("1050", lines)  # custody was fully remitted before the return: nothing leaves it

    def test_an_insured_order_cannot_be_collected_at_the_door(self):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 0, "order_type": "delivery", "driver_id": self.driver_id,
                "customer_address": "12 Nile St", "customer_id": self.customer_id, "collect_at_door": True, "insurance_policy_id": 1,
                "items": [{"medicine_id": self.med_id, "quantity": 1}]}
        r = self.c.post("/api/sales", headers=self.h["admin"], json=body)
        self.assertEqual(400, r.status_code, r.text)
        self.assertIn("insured", r.json()["detail"].lower() + r.text.lower())


if __name__ == "__main__":
    unittest.main()
