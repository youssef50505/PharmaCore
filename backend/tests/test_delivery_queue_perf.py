"""Delivery queue: a fixed number of queries however many orders are open.

The queue used to run about eight queries per order (branch, customer, cashier, claim, payments, controlled
dispensing, items, return items, plus one for the handovers and one for the events), so a busy branch got slower
with every order it took. These tests pin the count. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_delivery_perf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, DeliveryEvent, DeliveryRemittance, Driver, Sale, SalePayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BIG = 200          # orders in the branch queue
QUERY_BUDGET = 16  # the queue's fixed cost, with room for a couple of extra loads


class DeliveryQueuePerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            cls.admin_id, cls.branch_id = admin.id, admin.branch_id
            driver_user = User(username="drvperf", full_name_en="Driver", full_name_ar="سائق", password_hash="x",
                               role="delivery", branch_id=admin.branch_id, is_active=True)
            db.add(driver_user)
            db.flush()
            driver = Driver(name="drvperf", phone="01000000077", user_id=driver_user.id, is_active=True)
            customer = Customer(name_en="Door payer", name_ar="دافع", phone="01000000066", address="12 Nile St")
            db.add_all([driver, customer])
            db.flush()
            cls.driver_id, cls.customer_id = driver.id, customer.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.created: list = []

    def tearDown(self):
        """Remove only the orders this test wrote: the seeded database has sales of its own that must stay."""
        if not self.created:
            return
        db = SessionLocal()
        try:
            ids = self.created
            db.query(DeliveryRemittance).filter(DeliveryRemittance.sale_id.in_(ids)).delete(synchronize_session=False)
            db.query(DeliveryEvent).filter(DeliveryEvent.sale_id.in_(ids)).delete(synchronize_session=False)
            db.query(SalePayment).filter(SalePayment.sale_id.in_(ids)).delete(synchronize_session=False)
            db.query(Sale).filter(Sale.id.in_(ids)).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    # ---------------------------------------------------------------- helpers
    def _order(self, n, status="assigned", cash_at_door=True, collected=100.0, remitted=0.0, events=2):
        """One delivery order written straight to the database, so a big queue costs no API calls to build."""
        db = SessionLocal()
        try:
            sale = Sale(invoice_number=f"DEL-{n:04d}", branch_id=self.branch_id, cashier_id=self.admin_id,
                        customer_id=self.customer_id, subtotal=100.0, total_amount=100.0, amount_paid=0.0,
                        payment_method="cash", status="completed", order_type="delivery",
                        delivery_status=status, driver_id=self.driver_id, driver_name="drvperf",
                        cash_at_door=cash_at_door, delivery_collected=collected if status == "delivered" else 0.0,
                        customer_name="Door payer", customer_phone="01000000066", customer_address="12 Nile St")
            db.add(sale)
            db.flush()
            db.add(SalePayment(sale_id=sale.id, method="cash", amount=100.0))
            for i in range(events):
                db.add(DeliveryEvent(sale_id=sale.id, event=("assigned", "out_for_delivery")[i % 2],
                                     actor_id=self.admin_id, driver_id=self.driver_id, note=f"step {i}"))
            if remitted:
                db.add(DeliveryRemittance(sale_id=sale.id, branch_id=self.branch_id, shift_id=None,
                                          user_id=self.admin_id, amount=remitted))
            db.commit()
            self.created.append(sale.id)
            return sale.id
        finally:
            db.close()

    def _queue(self, expect=200):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        t0 = time.perf_counter()
        try:
            r = self.c.get("/api/delivery/queue?branch_id=%d" % self.branch_id, headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        elapsed = time.perf_counter() - t0
        self.assertEqual(200, r.status_code, r.text)
        return r.json(), n["v"], elapsed

    # ------------------------------------------------------------------ tests
    def test_query_count_does_not_grow_with_the_queue(self):
        for i in range(5):
            self._order(i)
        small, small_q, _ = self._queue()
        for i in range(5, BIG):
            self._order(i)
        big, big_q, big_t = self._queue()
        self.assertEqual(5, len(small))
        self.assertEqual(BIG, len(big))
        self.assertEqual(small_q, big_q, f"{small_q} queries for 5 orders but {big_q} for {BIG}")
        self.assertLessEqual(big_q, QUERY_BUDGET, f"{big_q} queries for {BIG} orders")
        self.assertLess(big_t, 2.0, f"{BIG} open orders took {big_t:.2f}s")

    def test_each_order_carries_its_own_events_and_handover_totals(self):
        self._order(1, events=3)
        self._order(2, status="delivered", collected=100.0, remitted=40.0)
        rows, _, _ = self._queue()
        by_invoice = {r["invoice_number"]: r for r in rows}
        self.assertEqual(3, len(by_invoice["DEL-0001"]["delivery_events"]))
        self.assertEqual("drvperf", by_invoice["DEL-0001"]["delivery_events"][0]["driver_name"])
        self.assertEqual(2, len(by_invoice["DEL-0002"]["delivery_events"]))
        self.assertEqual(40.0, by_invoice["DEL-0002"]["delivery_remitted"])
        self.assertEqual(60.0, by_invoice["DEL-0002"]["delivery_unremitted"])
        self.assertEqual(0.0, by_invoice["DEL-0001"]["delivery_unremitted"])  # nothing collected yet

    def test_delivered_order_leaves_the_queue_only_when_the_cash_is_all_in(self):
        self._order(1, status="delivered", collected=100.0, remitted=100.0)   # fully handed over: gone
        self._order(2, status="delivered", collected=100.0, remitted=99.99)   # a piaster short: still there
        self._order(3, status="delivered", cash_at_door=False, collected=0.0)  # paid at the till: gone
        rows, _, _ = self._queue()
        self.assertEqual(["DEL-0002"], [r["invoice_number"] for r in rows])

    def test_history_reads_the_events_without_building_the_whole_invoice(self):
        sale_id = self._order(1, events=4)
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(f"/api/sales/{sale_id}/delivery", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(4, len(r.json()))
        self.assertLessEqual(n["v"], 4, f"history used {n['v']} queries")
