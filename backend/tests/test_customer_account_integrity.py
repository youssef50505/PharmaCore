"""Customer accounts, part two: the money has to reconcile whatever route it took.

Every case here is a bookkeeping invariant the owner relies on when he looks at a customer's page:
the statement explains the debt (nothing left unexplained that a sale, a return or a payment caused), the
"total spent" figure matches the money the pharmacy kept, and a hand edit of a debt leaves an audit trail
with both figures in it. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custintegrity_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'integrity.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Driver, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class CustomerAccountIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                                   Medicine.controlled_class == "").first().id
            drv = User(username="drvi", full_name_en="Driver", full_name_ar="Driver", password_hash=hash_password("pw12345678"),
                       role="delivery", branch_id=1, is_active=True)
            db.add(drv)
            db.flush()
            driver = Driver(name="drvi", phone="01000000011", user_id=drv.id, is_active=True)
            db.add(driver)
            db.commit()
            cls.driver_id = driver.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})
        opened = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        assert opened.status_code == 200, opened.text
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # helpers -----------------------------------------------------------------
    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.h["admin"],
                        json={"name_en": f"Integ{self.n}", "phone": f"0150000{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def sale(self, cust, *, method="credit", paid=0, qty=2, **extra):
        r = self.c.post("/api/sales", headers=self.h["admin"],
                        json={"branch_id": 1, "customer_id": cust, "payment_method": method, "amount_paid": paid,
                              "items": [{"medicine_id": self.med_id, "quantity": qty}], **extra})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def pay(self, cust, amount, method="card"):
        return self.c.post(f"/api/customers/{cust}/payments", headers=self.h["admin"],
                           json={"amount": amount, "method": method, "branch_id": 1})

    def row(self, cust):
        rows = self.c.get("/api/customers", headers=self.h["admin"]).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        return next(r for r in rows if r["id"] == cust)

    def statement(self, cust, **params):
        r = self.c.get(f"/api/customers/{cust}/statement", headers=self.h["admin"], params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def return_item(self, sale, quantity=1):
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h["admin"],
                        json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": quantity}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # cases -------------------------------------------------------------------
    def test_a_short_collection_at_the_door_shows_on_the_statement(self):
        """The driver came back short and the difference became debt: the statement must show that debit, not hide it
        behind 'unreconciled' as if someone had typed a new balance."""
        cu = self.customer()
        order = self.c.post("/api/sales", headers=self.h["admin"],
                            json={"branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 0,
                                  "order_type": "delivery", "driver_id": self.driver_id, "customer_address": "12 Nile St",
                                  "collect_at_door": True, "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(order.status_code, 200, order.text)
        order = order.json()
        total = Decimal(str(order["total_amount"]))
        collected = Decimal("1.00")
        self.assertEqual(self.c.post(f"/api/sales/{order['id']}/delivery/start", headers=self.h["admin"], json={}).status_code, 200)
        delivered = self.c.post(f"/api/sales/{order['id']}/delivery/deliver", headers=self.h["admin"],
                                json={"collected_amount": float(collected)})
        self.assertEqual(delivered.status_code, 200, delivered.text)

        short = total - collected
        data = self.statement(cu)
        self.assertAlmostEqual(self.row(cu)["debt_balance"], float(short), places=2)
        kinds = [line["type"] for line in data["lines"]]
        self.assertIn("delivery_shortfall", kinds)
        line = next(x for x in data["lines"] if x["type"] == "delivery_shortfall")
        self.assertAlmostEqual(line["debit"], float(short), places=2)
        self.assertAlmostEqual(data["closing_balance"], float(short), places=2)
        self.assertAlmostEqual(data["unreconciled"], 0.0, places=2)

    def test_the_shortfall_line_is_gone_once_the_customer_pays_it(self):
        cu = self.customer()
        order = self.c.post("/api/sales", headers=self.h["admin"],
                            json={"branch_id": 1, "customer_id": cu, "payment_method": "cash", "amount_paid": 0,
                                  "order_type": "delivery", "driver_id": self.driver_id, "customer_address": "12 Nile St",
                                  "collect_at_door": True, "items": [{"medicine_id": self.med_id, "quantity": 1}]}).json()
        self.c.post(f"/api/sales/{order['id']}/delivery/start", headers=self.h["admin"], json={})
        self.c.post(f"/api/sales/{order['id']}/delivery/deliver", headers=self.h["admin"], json={"collected_amount": 1.0})
        owed = self.row(cu)["debt_balance"]
        self.assertEqual(self.pay(cu, owed).status_code, 200)
        data = self.statement(cu)
        self.assertAlmostEqual(data["closing_balance"], 0.0, places=2)
        self.assertAlmostEqual(data["unreconciled"], 0.0, places=2)

    def test_total_spent_is_net_of_what_was_handed_back(self):
        """A partial return gives money back; counting the full invoice would tell the owner this customer is worth
        more than the pharmacy kept, and the dashboard already nets refunds the same way."""
        cu = self.customer()
        sale = self.sale(cu, method="cash", paid=100000, qty=2)
        self.assertAlmostEqual(self.row(cu)["total_spent"], sale["total_amount"], places=2)
        ret = self.return_item(sale, 1)
        kept = Decimal(str(sale["total_amount"])) - Decimal(str(ret["refund_amount"]))
        self.assertAlmostEqual(self.row(cu)["total_spent"], float(kept), places=2)
        self.assertEqual(self.row(cu)["total_orders"], 1)

    def test_a_fully_refunded_invoice_leaves_the_spent_figure_alone(self):
        cu = self.customer()
        sale = self.sale(cu, method="cash", paid=100000)
        self.assertEqual(self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h["admin"]).status_code, 200)
        self.assertAlmostEqual(self.row(cu)["total_spent"], 0.0, places=2)

    def test_a_hand_edit_of_the_debt_is_audited_with_both_figures(self):
        cu = self.customer()
        self.sale(cu, qty=2)
        before = self.row(cu)["debt_balance"]
        r = self.c.put(f"/api/customers/{cu}", headers=self.h["admin"], json={"debt_balance": 50})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            entry = (db.query(AuditLog).filter(AuditLog.action == "CUSTOMER_UPDATED", AuditLog.entity_id == str(cu))
                     .order_by(AuditLog.id.desc()).first())
        finally:
            db.close()
        self.assertIsNotNone(entry)
        self.assertIn(f"{before:.2f}", entry.details)
        self.assertIn("50.00", entry.details)
        self.assertEqual(entry.severity, "warning")
        self.assertAlmostEqual(self.statement(cu)["unreconciled"], float(Decimal("50") - Decimal(str(before))), places=2)

    def test_every_statement_line_carries_the_running_balance_forward(self):
        cu = self.customer()
        sale = self.sale(cu, paid=10)
        self.return_item(sale, 1)
        self.pay(cu, 5)
        self.pay(cu, 5, method="cash")
        data = self.statement(cu)
        running = Decimal("0")
        for line in data["lines"]:
            running += Decimal(str(line["debit"])) - Decimal(str(line["credit"]))
            self.assertAlmostEqual(Decimal(str(line["balance"])), running, places=2)
        self.assertAlmostEqual(Decimal(str(data["closing_balance"])), running, places=2)
        self.assertAlmostEqual(data["closing_balance"], data["current_debt_balance"], places=2)
        self.assertAlmostEqual(data["unreconciled"], 0.0, places=2)

    def test_a_period_statement_opens_at_the_balance_of_that_day(self):
        """Filtering by date must give the balance carried in, then only the movements of the period."""
        cu = self.customer()
        self.sale(cu, qty=1)
        self.sale(cu, qty=1)
        data = self.statement(cu, **{"to": "2000-01-01"})
        self.assertEqual(data["lines"], [])
        self.assertAlmostEqual(data["closing_balance"], 0.0, places=2)
        today = self.statement(cu)
        self.assertAlmostEqual(today["opening_balance"], 0.0, places=2)
        self.assertEqual(len(today["lines"]), 2)

    def test_paying_the_last_piastre_leaves_a_clean_zero_and_nothing_more(self):
        cu = self.customer()
        sale = self.sale(cu, qty=1)
        owed = sale["total_amount"]
        cleared = self.pay(cu, owed, method="cash")
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertAlmostEqual(cleared.json()["debt_balance"], 0.0, places=2)
        again = self.pay(cu, 0.01)
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.json()["code"], "payment_exceeds_debt")
        self.assertAlmostEqual(self.row(cu)["debt_balance"], 0.0, places=2)


if __name__ == "__main__":
    unittest.main()
