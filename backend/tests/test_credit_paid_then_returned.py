"""Paid-then-returned: a customer who paid part or all of a credit debt (or a short door collection) and then
returns or refunds gets the paid part back as cash; only the still-unpaid remainder cancels debt. The split is
stored on the return/refund so later payments cannot move past drawer figures. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_paidreturn_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'paidreturn.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Driver, Medicine, MedicineBatch, Sale, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class CreditPaidThenReturnedTests(unittest.TestCase):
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
            cust = Customer(name_en="Payer", name_ar="دافع", phone="01000000077", address="12 Nile St")
            db.add(cust)
            drv = User(username="drvp", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            db.add(Driver(name="drvp", phone="01000000098", user_id=drv.id, is_active=True))
            db.commit()
            self.cust_id = cust.id
            self.driver_id = db.query(Driver).filter(Driver.user_id == drv.id).first().id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    def figures(self):
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]

    def customer(self):
        with SessionLocal() as db:
            c = db.get(Customer, self.cust_id)
            return float(c.debt_balance or 0), int(c.loyalty_points or 0)

    def credit_sale(self, paid=0, qty=2):
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "customer_id": self.cust_id, "payment_method": "credit",
                                                            "items": [{"medicine_id": self.med_id, "quantity": qty}], "amount_paid": paid})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def pay(self, amount):
        r = self.c.post(f"/api/customers/{self.cust_id}/payments", headers=self.h,
                        json={"amount": amount, "method": "cash", "branch_id": 1})
        self.assertEqual(200, r.status_code, r.text)

    def return_all(self, sale):
        item = sale["items"][0]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": item["quantity"]}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def test_unpaid_credit_return_keeps_the_debt_first_rule(self):
        sale = self.credit_sale(paid=5)
        total = float(sale["total_amount"])
        debt_before, _ = self.customer()
        ret = self.return_all(sale)
        self.assertAlmostEqual(total - 5, float(ret["debt_part"]), places=2)
        debt_after, _ = self.customer()
        self.assertAlmostEqual(debt_before - debt_after, total - 5, places=2)

    def test_fully_paid_credit_return_comes_back_all_cash(self):
        expected_before = self.figures()["expected_cash"]
        sale = self.credit_sale()
        total = float(sale["total_amount"])
        self.pay(total)
        debt, points = self.customer()
        self.assertAlmostEqual(0.0, debt, places=2)
        cash_refunds_before = self.figures()["cash_refunds"]
        ret = self.return_all(sale)
        self.assertAlmostEqual(0.0, float(ret["debt_part"]), places=2)
        debt_after, points_after = self.customer()
        self.assertAlmostEqual(0.0, debt_after, places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, total, places=2)
        self.assertAlmostEqual(self.figures()["expected_cash"], expected_before, places=2)
        # the points the debt payment earned go back with the money
        self.assertEqual(points - int(total // 20), points_after)

    def test_partially_paid_credit_return_splits_cash_and_debt(self):
        sale = self.credit_sale()
        total = float(sale["total_amount"])
        self.pay(total - 10)  # 10 still owed
        cash_refunds_before = self.figures()["cash_refunds"]
        ret = self.return_all(sale)
        self.assertAlmostEqual(10.0, float(ret["debt_part"]), places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, total - 10, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(0.0, debt, places=2)

    def test_multi_payment_then_whole_refund_comes_back_all_cash(self):
        expected_before = self.figures()["expected_cash"]
        sale = self.credit_sale()
        total = float(sale["total_amount"])
        self.pay(50)
        self.pay(total - 50)
        cash_refunds_before = self.figures()["cash_refunds"]
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(0.0, float(r.json()["refund_debt_cancelled"]), places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, total, places=2)
        self.assertAlmostEqual(self.figures()["expected_cash"], expected_before, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(0.0, debt, places=2)

    def test_partial_returns_after_partial_payment_add_up(self):
        sale = self.credit_sale()
        total = float(sale["total_amount"])
        self.pay(total - 10)
        item = sale["items"][0]
        cash_refunds_before = self.figures()["cash_refunds"]
        # first half: 10 cancels the unpaid debt, the rest is cash
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        first = r.json()
        self.assertAlmostEqual(10.0, float(first["debt_part"]), places=2)
        # second half: nothing left to cancel, all cash
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        second = r.json()
        self.assertAlmostEqual(0.0, float(second["debt_part"]), places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, total - 10, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(0.0, debt, places=2)

    def test_a_credit_down_payment_under_the_bill_stores_no_negative_change(self):
        """A credit sale part-paid at the counter stores 0 change, never a negative one (M35 probe)."""
        sale = self.credit_sale(paid=30, qty=2)
        total = float(sale["total_amount"])
        self.assertLess(30.0, total)
        self.assertEqual(0.0, float(sale["change_amount"]))

    def test_a_no_invoice_return_settles_the_debt_before_the_drawer_pays_anything(self):
        """A named customer who owes money gets the balance settled first, and never more than the return is worth.

        The customer owes the whole credit invoice and brings one unit back without it: the return's value comes off
        the debt and the drawer pays nothing. Settling the larger of the two figures would cancel 500.00 of debt for
        a 100.00 return."""
        self.credit_sale(qty=2)
        debt_before, _ = self.customer()
        self.assertGreater(debt_before, 0.0)
        with SessionLocal() as db:
            bid = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id,
                                                MedicineBatch.branch_id == 1,
                                                MedicineBatch.status == "active").first().id
        cash_before = self.figures()["cash_refunds"]
        r = self.c.post("/api/returns", headers=self.h,
                        json={"items": [{"medicine_id": self.med_id, "quantity": 1, "batch_id": bid}],
                              "refund_method": "cash", "customer_id": self.cust_id,
                              "reason": "brought it back without the invoice"})
        self.assertEqual(200, r.status_code, r.text)
        value = float(r.json()["refund_amount"])
        debt_after, _ = self.customer()
        self.assertAlmostEqual(debt_before - debt_after, value, places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_before, 0.0, places=2)

    def test_payments_settle_the_oldest_debt_first(self):
        older = self.credit_sale(qty=1)
        newer = self.credit_sale(qty=2)
        older_total, newer_total = float(older["total_amount"]), float(newer["total_amount"])
        self.pay(older_total + 20)  # settles the older invoice and 20 of the newer one
        cash_refunds_before = self.figures()["cash_refunds"]
        ret = self.return_all(newer)
        self.assertAlmostEqual(newer_total - 20, float(ret["debt_part"]), places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, 20.0, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(0.0, debt, places=2)

    def test_payments_settle_credit_debt_before_a_newer_door_shortfall(self):
        credit = self.credit_sale(qty=1)  # the older debt
        door = self.door_sale()  # the newer one: 30 short at the door
        sid, door_total = self.deliver_short(door, 30.0)
        debt, _ = self.customer()
        self.assertAlmostEqual(float(credit["total_amount"]) + 30.0, debt, places=2)
        self.pay(float(credit["total_amount"]) + 10)  # settles the credit invoice and 10 of the shortfall
        cash_refunds_before = self.figures()["cash_refunds"]
        r = self.c.post(f"/api/sales/{sid}/refund", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(20.0, float(r.json()["refund_debt_cancelled"]), places=2)
        # the remitted collection plus the 10 of paid shortfall come back as cash
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, door_total - 20.0, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(0.0, debt, places=2)

    def test_points_clawback_floors_at_zero_and_never_blocks(self):
        sale = self.credit_sale()
        total = float(sale["total_amount"])
        self.pay(total)
        with SessionLocal() as db:  # the customer spent most of the points already
            db.get(Customer, self.cust_id).loyalty_points = 2
            db.commit()
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        _, points = self.customer()
        self.assertEqual(0, points)

    def test_payments_settle_a_door_shortfall_before_a_newer_credit_debt(self):
        door = self.door_sale()  # the older debt: 40 short at the door
        sid, door_total = self.deliver_short(door, 40.0)
        credit = self.credit_sale(qty=1)  # the newer debt
        credit_total = float(credit["total_amount"])
        self.pay(40.0 + 20)  # settles the shortfall and 20 of the credit debt
        cash_refunds_before = self.figures()["cash_refunds"]
        r = self.c.post(f"/api/sales/{sid}/refund", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        # the shortfall was fully paid: everything the drawer took (collection + 40) comes back
        self.assertAlmostEqual(0.0, float(r.json()["refund_debt_cancelled"]), places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, door_total, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(credit_total - 20, debt, places=2)

    def test_two_returns_on_one_door_sale_cancel_the_shortfall_then_pay_cash(self):
        sale = self.door_sale()
        sid, total = self.deliver_short(sale, 30.0)
        item = sale["items"][0]
        cash_refunds_before = self.figures()["cash_refunds"]
        # first half: cancels the shortfall as far as it goes
        r = self.c.post(f"/api/sales/{sid}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        first = r.json()
        first_debt = min(float(first["refund_amount"]), 30.0)
        self.assertAlmostEqual(first_debt, float(first["debt_part"]), places=2)
        # second half: nothing left to cancel, all cash from the remitted collection
        r = self.c.post(f"/api/sales/{sid}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        second = r.json()
        self.assertAlmostEqual(0.0, float(second["debt_part"]), places=2)
        expected_cash_back = (float(first["refund_amount"]) - first_debt) + float(second["refund_amount"])
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, expected_cash_back, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(30.0 - first_debt, debt, places=2)

    def test_return_receipt_pdf_downloads(self):
        sale = self.credit_sale()
        total = float(sale["total_amount"])
        self.pay(total - 10)
        ret = self.return_all(sale)
        r = self.c.get(f"/api/returns/{ret['id']}/receipt/pdf", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        self.assertTrue(r.content.startswith(b"%PDF"))
        r = self.c.get("/api/returns/999999/receipt/pdf", headers=self.h)
        self.assertEqual(404, r.status_code)

    def test_no_invoice_return_receipt_pdf_downloads(self):
        # a stand-alone return (no invoice link) has a receipt too: empty invoice number, no split rows
        self.credit_sale()  # branch sales bound the no-invoice allowance
        with SessionLocal() as db:
            from app.models import MedicineBatch
            bid = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id,
                                                 MedicineBatch.branch_id == 1, MedicineBatch.status == "active").first().id
        r = self.c.post("/api/returns", headers=self.h,
                        json={"items": [{"medicine_id": self.med_id, "quantity": 1, "batch_id": bid}],
                              "refund_method": "cash", "reason": "customer came back without the invoice"})
        self.assertEqual(200, r.status_code, r.text)
        self.assertIsNone(r.json()["sale_id"])
        r = self.c.get(f"/api/returns/{r.json()['id']}/receipt/pdf", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        self.assertTrue(r.content.startswith(b"%PDF"))

    def door_sale(self):
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "payment_method": "cash", "amount_paid": 0,
                                                            "order_type": "delivery", "driver_id": self.driver_id,
                                                            "customer_id": self.cust_id, "customer_address": "12 Nile St",
                                                            "collect_at_door": True,
                                                            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def deliver_short(self, sale, short):
        sid, total = sale["id"], float(sale["total_amount"])
        collected = round(total - short, 2)
        self.assertEqual(200, self.c.post(f"/api/sales/{sid}/delivery/start", headers=self.h, json={}).status_code)
        r = self.c.post(f"/api/sales/{sid}/delivery/deliver", headers=self.h, json={"collected_amount": collected})
        self.assertEqual(200, r.status_code, r.text)
        r = self.c.post(f"/api/sales/{sid}/delivery/remit", headers=self.h, json={"amount": collected})
        self.assertEqual(200, r.status_code, r.text)
        return sid, total

    def test_door_shortfall_paid_then_refunded_comes_back_all_cash(self):
        expected_before = self.figures()["expected_cash"]
        sale = self.door_sale()
        sid, total = self.deliver_short(sale, 10.0)
        debt, _ = self.customer()
        self.assertAlmostEqual(10.0, debt, places=2)
        self.pay(10)
        cash_refunds_before = self.figures()["cash_refunds"]
        r = self.c.post(f"/api/sales/{sid}/refund", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(0.0, float(r.json()["refund_debt_cancelled"]), places=2)
        # the drawer gives back the remitted collection plus the debt payment
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, total, places=2)
        self.assertAlmostEqual(self.figures()["expected_cash"], expected_before, places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(0.0, debt, places=2)

    def test_door_shortfall_unpaid_return_cancels_debt_instead_of_over_refunding(self):
        sale = self.door_sale()
        sid, total = self.deliver_short(sale, 60.0)
        item = sale["items"][0]
        cash_refunds_before = self.figures()["cash_refunds"]
        r = self.c.post(f"/api/sales/{sid}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(200, r.status_code, r.text)
        ret = r.json()
        refund = float(ret["refund_amount"])
        self.assertAlmostEqual(min(refund, 60.0), float(ret["debt_part"]), places=2)
        self.assertAlmostEqual(self.figures()["cash_refunds"] - cash_refunds_before, refund - min(refund, 60.0), places=2)
        debt, _ = self.customer()
        self.assertAlmostEqual(60.0 - min(refund, 60.0), debt, places=2)


if __name__ == "__main__":
    unittest.main()
