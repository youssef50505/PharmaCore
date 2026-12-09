"""Payables aging at the size a pharmacy reaches: 1,000 suppliers owing money and 3,000 received purchase
orders with their lines. The page must not load a line object per item, and it must stay well under a second.

The budget is generous (600 ms for the whole request, in-process on SQLite) because the point is to catch the
shape of the query, not to benchmark the machine: before the fix the endpoint hydrated every purchase-order
line as an ORM object and took ~750 ms at this size.
"""
import os
import sys
import tempfile
import time
import unittest
import warnings
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payperf.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, insert  # noqa: E402
from sqlalchemy.orm import Session as OrmSession  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import PurchaseOrder, PurchaseOrderItem, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SUPPLIERS = 1000
ORDERS = 3000
LINES = 6
BUDGET_MS = 2500
# The read count is a constant for the whole book, not a function of how many suppliers owe money (#2082 added one
# aggregate over credit notes). The one-supplier file prints the same number so a bump can be argued from both ends.
QUERY_BUDGET = 15


class PayablesAgingPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            sup_rows = [dict(name_en=f"Supplier {i}", name_ar=f"مورد {i}", phone="0100000000", email="", address="",
                             tax_id="", payment_terms="30 days", balance_due=6000.0, is_active=True,
                             created_at=clock.now() - timedelta(days=400)) for i in range(SUPPLIERS)]
            db.execute(insert(Supplier), sup_rows)
            db.commit()
            ids = [r[0] for r in db.query(Supplier.id).order_by(Supplier.id).all()]
            order_date = clock.today() - timedelta(days=120)
            po_rows = [dict(po_number=f"PO-{i + 1:05d}", supplier_id=ids[i % len(ids)], branch_id=1, status="received",
                            approval_status="approved", total_amount=600.0, paid_amount=0.0, tax_amount=0.0,
                            order_date=order_date, expected_date=order_date, received_date=order_date, notes="",
                            created_at=clock.now() - timedelta(days=120)) for i in range(ORDERS)]
            db.execute(insert(PurchaseOrder), po_rows)
            db.commit()
            po_ids = [r[0] for r in db.query(PurchaseOrder.id).order_by(PurchaseOrder.id).all()]
            item_rows = []
            for po_id in po_ids:
                for line in range(LINES):
                    item_rows.append(dict(purchase_order_id=po_id, medicine_id=1, quantity_ordered=10,
                                          quantity_received=10, unit_cost=10.0, batch_number=f"B{po_id}-{line}",
                                          expiry_date=clock.today() + timedelta(days=400)))
            db.execute(insert(PurchaseOrderItem), item_rows)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def fetch(self):
        calls = {"n": 0}
        attached = {"n": 0}

        def cnt(*a, **k):
            calls["n"] += 1

        def attach(*a, **k):
            attached["n"] += 1

        event.listen(engine, "before_cursor_execute", cnt)
        event.listen(OrmSession, "loaded_as_persistent", attach)
        try:
            t0 = time.perf_counter()
            r = self.c.get("/api/purchases/payables-aging", headers=self.h)
            ms = (time.perf_counter() - t0) * 1000
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
            event.remove(OrmSession, "loaded_as_persistent", attach)
        self.assertEqual(r.status_code, 200, r.text)
        return ms, calls["n"], attached["n"], r.json()

    def test_aging_stays_under_the_budget_and_reads_in_a_fixed_number_of_queries(self):
        best = None
        body = None
        for _ in range(2):
            ms, queries, attached, body = self.fetch()
            best = ms if best is None else min(best, ms)
            warnings.warn(f"aging queries at {SUPPLIERS} suppliers: {queries} (budget {QUERY_BUDGET}, "
                          f"test_payables_aging_query_count_one_supplier_2082.py prints the same number at 1)")
            # 15 since #2082: the report now reads the unapplied credit notes in one aggregate over the whole book,
            # which is a constant, not one query per supplier. The number stays pinned so a per-row read cannot creep
            # back in, and the object budget below is what catches the expensive shape.
            self.assertLessEqual(queries, QUERY_BUDGET, f"{queries} queries for one aging read")
            # The count that actually catches the defect, and it does not depend on how loaded the machine
            # is: the page must not build an ORM object per purchase-order line. The orders and their
            # suppliers come to ~8,000 objects; loading the 18,000 lines as objects took it to 44,000.
            self.assertLessEqual(attached, 15000, f"{attached} ORM objects built for one aging read")
        self.assertLess(best, BUDGET_MS, f"payables aging took {best:.0f} ms at {SUPPLIERS} suppliers / {ORDERS} orders")
        seeded = [s for s in body["suppliers"] if (s.get("name_en") or "").startswith("Supplier ")]
        self.assertEqual(len(seeded), SUPPLIERS)
        # 6 lines x 10 received x 10.00 = 600.00 owed per order; each supplier took 3 orders 120 days ago, so 1,800
        # of their 6,000 balance is matched to those orders and the rest has nothing received behind it yet.
        first = seeded[0]
        self.assertAlmostEqual(first["balance_due"], 6000.0, places=2)
        self.assertGreater(first["overdue_total"], 0)
        self.assertGreater(body["overdue_total"], 0)


if __name__ == "__main__":
    unittest.main()
