"""One idempotency key, eight threads released together, on the money paths that write a document.

A sequential retry is already pinned elsewhere (the replay returns the first document). This file pins the shape that
a sequential test cannot see: eight requests that arrive at the same instant with the same key. The failure it looks
for is not a status code - it is a run where every thread succeeds and two documents appear.

Runs only on a real Postgres. SQLite serialises writers, so a clean run there proves nothing about the server the shop
actually uses; a skip here means "not measured", never "measured and safe".
"""
import os
import sys
import threading
import uuid
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

# The shard runs with demo data on, so the seed writes the demo owner (password admin123) and skips the
# minimal one; with demo data off it writes an owner only when PHARMACORE_ADMIN_PASSWORD is set. The
# tests below log in as whichever owner the database actually has.
os.environ.setdefault("PHARMACORE_ADMIN_PASSWORD", "admin12345")
DEMO_ADMIN_PASSWORD = "admin123"

THREADS = 8


@unittest.skipUnless(engine.dialect.name == "postgresql",
                     "needs a real Postgres: SQLite serialises writers, so a pass here would be inconclusive, not green")
class MoneyPathsConcurrency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Every module in the sharded suite resets the schema in setUpClass; this file relied on a neighbour
        # having done it, so alone on the tests-alone lane's empty database the first seed query died with
        # "relation branches does not exist" (#2483).
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def setUp(self):
        self.c = TestClient(app, raise_server_exceptions=False)
        with SessionLocal() as db:
            seed_database(db)
            m = Medicine(name_en="CONC", name_ar="تزامن", barcode="622" + uuid.uuid4().hex[:10].upper(),
                         purchase_price=50, selling_price=100, min_stock=0)
            db.add(m)
            db.flush()
            self.mid = m.id
            db.commit()
        self.batch = "C" + uuid.uuid4().hex[:8]
        password = DEMO_ADMIN_PASSWORD if os.getenv("PHARMACORE_DEMO_DATA") == "1" else os.environ["PHARMACORE_ADMIN_PASSWORD"]
        self.h = login_headers(self.c, {"admin": ("admin", password)})["admin"]
        self.tok = self.h["Authorization"].split(" ", 1)[1]
        # Named per test and with a digits-only phone: the shard shares one database between modules, so a fixed
        # name collides with a supplier an earlier module created, and a phone built from uuid hex is refused.
        status, sup = self.call("POST", "/api/suppliers", {
            "name_en": f"SC {uuid.uuid4().hex[:6]}", "name_ar": "مورد",
            "phone": "010" + str(uuid.uuid4().int)[:8]})
        self.assertEqual(status, 200, f"supplier create answered {status}: {sup}")
        status, po = self.call("POST", "/api/purchases", {
            "supplier_id": sup["id"], "branch_id": 1,
            "items": [{"medicine_id": self.mid, "quantity_ordered": 100, "unit_cost": 50.0}]})
        self.assertEqual(status, 200, f"purchase order create answered {status}: {po}")
        with SessionLocal() as db:
            iid = db.execute(text("SELECT id FROM purchase_order_items WHERE purchase_order_id=:p"), {"p": po["id"]}).scalar()
        self.call("POST", f"/api/purchases/{po['id']}/receive",
                  {"items": [{"item_id": iid, "quantity_received": 100, "batch_number": self.batch, "expiry_date": "2028-01-01"}]})
        self.call("POST", "/api/shifts/open", {"branch_id": 1, "opening_cash": 0})

    def call(self, method, path, body=None):
        r = self.c.request(method, path, json=body, headers=self.h)
        try:
            return r.status_code, r.json()
        except Exception:
            return r.status_code, {}

    def counts(self):
        with SessionLocal() as db:
            one = lambda sql: db.execute(text(sql)).scalar()  # noqa: E731
            return {
                "sales": one("SELECT count(*) FROM sales"),
                "sale_items": one("SELECT count(*) FROM sale_items"),
                "sale_returns": one("SELECT count(*) FROM sale_returns"),
                "sale_return_items": one("SELECT count(*) FROM sale_return_items"),
                "customer_payments": one("SELECT count(*) FROM customer_payments"),
                "batch_qty": one(f"SELECT quantity FROM medicine_batches WHERE batch_number='{self.batch}'"),
            }

    def burst(self, path, body, key):
        """Every thread waits on the same barrier, so they reach the server together rather than in a queue."""
        barrier = threading.Barrier(THREADS)

        def one(_):
            c = TestClient(app, raise_server_exceptions=False)
            barrier.wait()
            r = c.post(path, json=body, headers={"Authorization": "Bearer " + self.tok, "Idempotency-Key": key})
            return r.status_code

        with ThreadPoolExecutor(max_workers=THREADS) as ex:
            return list(ex.map(one, range(THREADS)))

    def test_eight_simultaneous_sales_with_one_key_write_one_document(self):
        before = self.counts()
        statuses = self.burst("/api/sales", {"branch_id": 1, "payment_method": "cash", "amount_paid": 114.0,
                                             "items": [{"medicine_id": self.mid, "quantity": 1, "unit": "box"}],
                                             "idempotency_key": "conc-sale-1"}, "conc-sale-1")
        after = self.counts()
        self.assertEqual(after["sales"] - before["sales"], 1, f"one sale expected, got {after['sales'] - before['sales']} ({statuses})")
        self.assertEqual(after["sale_items"] - before["sale_items"], 1, f"sale lines follow the document ({statuses})")
        self.assertEqual(after["batch_qty"], before["batch_qty"] - 1, f"one box leaves stock, not {before['batch_qty'] - after['batch_qty']} ({statuses})")
        self.assertNotIn(500, statuses, f"no request may fail with a server error ({statuses})")

    def test_eight_simultaneous_payments_with_one_key_write_one_row(self):
        cust = self.call("POST", "/api/customers", {"name_en": "CONC CUST", "name_ar": "عميل", "phone": "011" + str(uuid.uuid4().int)[:8], "address": "Ismailia"})[1]
        self.call("POST", "/api/sales", {"branch_id": 1, "customer_id": cust["id"], "payment_method": "credit", "amount_paid": 0.0,
                                         "items": [{"medicine_id": self.mid, "quantity": 2, "unit": "box"}]})
        before = self.counts()
        statuses = self.burst(f"/api/customers/{cust['id']}/payments",
                              {"amount": 50.0, "method": "cash", "branch_id": 1}, "conc-pay-1")
        after = self.counts()
        self.assertEqual(after["customer_payments"] - before["customer_payments"], 1,
                         f"one payment row expected, got {after['customer_payments'] - before['customer_payments']} ({statuses})")
        self.assertNotIn(500, statuses, f"no request may fail with a server error ({statuses})")

    def test_eight_simultaneous_returns_with_one_key_write_one_document(self):
        cust = self.call("POST", "/api/customers", {"name_en": "CONC RET", "name_ar": "عميل٢", "phone": "012" + str(uuid.uuid4().int)[:8], "address": "Ismailia"})[1]
        sale = self.call("POST", "/api/sales", {"branch_id": 1, "customer_id": cust["id"], "payment_method": "credit", "amount_paid": 0.0,
                                               "items": [{"medicine_id": self.mid, "quantity": 2, "unit": "box"}]})[1]
        with SessionLocal() as db:
            si = db.execute(text("SELECT id FROM sale_items WHERE sale_id=:s"), {"s": sale["id"]}).scalar()
        before = self.counts()
        statuses = self.burst(f"/api/sales/{sale['id']}/returns",
                              {"items": [{"sale_item_id": si, "quantity": 1}], "reason": "concurrency"}, "conc-ret-1")
        after = self.counts()
        self.assertEqual(after["sale_returns"] - before["sale_returns"], 1,
                         f"one return document expected, got {after['sale_returns'] - before['sale_returns']} ({statuses})")
        self.assertEqual(after["sale_return_items"] - before["sale_return_items"], 1, f"return lines follow the document ({statuses})")
        self.assertEqual(after["batch_qty"], before["batch_qty"] + 1, f"one box returns to stock ({statuses})")
        self.assertNotIn(500, statuses, f"no request may fail with a server error ({statuses})")


if __name__ == "__main__":
    unittest.main()
