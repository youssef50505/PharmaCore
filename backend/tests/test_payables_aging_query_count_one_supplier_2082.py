"""The payables aging reads in the same number of queries at one supplier as at a thousand (#2082).

`test_payables_aging_perf.py` pins the count at 1,000 suppliers. A pinned number on its own only says "not more than
this once"; it does not say the number is independent of the size of the book, which is the property the guard exists
for. This file is the small end of the same measurement: one supplier, one received order, one line, the same request,
the same count. Both files print their number so a bump can be argued from evidence instead of from a diff.

If a change makes the aging read one query per supplier, the perf file fails and this one passes: the pair is what
tells a constant read from a per-row one.
"""
import os
import sys
import tempfile
import unittest
import warnings
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_paycount_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'paycount.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import PurchaseOrder, PurchaseOrderItem, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# the same ceiling test_payables_aging_perf.py pins at 1,000 suppliers
QUERY_BUDGET = 15


class PayablesAgingQueryCountOneSupplier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            sup = Supplier(name_en="One Supplier", name_ar="مورد واحد", phone="0100000000", email="", address="",
                           tax_id="", payment_terms="30 days", balance_due=600.0, is_active=True,
                           created_at=clock.now() - timedelta(days=400))
            db.add(sup)
            db.commit()
            order_date = clock.today() - timedelta(days=120)
            po = PurchaseOrder(po_number="PO-ONLY-1", supplier_id=sup.id, branch_id=1, status="received",
                               approval_status="approved", total_amount=600.0, paid_amount=0.0, tax_amount=0.0,
                               order_date=order_date, expected_date=order_date, received_date=order_date, notes="",
                               created_at=clock.now() - timedelta(days=120))
            db.add(po)
            db.commit()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=1, quantity_ordered=10,
                                     quantity_received=10, unit_cost=10.0, batch_number="B-ONLY-1",
                                     expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_one_supplier_reads_in_the_same_number_of_queries_as_a_thousand(self):
        calls = {"n": 0}

        def cnt(*a, **k):
            calls["n"] += 1

        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get("/api/purchases/payables-aging", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text)
        warnings.warn(f"aging queries at 1 supplier: {calls['n']} (budget {QUERY_BUDGET}, "
                      f"test_payables_aging_perf.py prints the same number at 1,000)")
        self.assertLessEqual(calls["n"], QUERY_BUDGET, f"{calls['n']} queries for one aging read at one supplier")
        # the demo shop carries suppliers of its own, so the check is that ours is in the answer, not that it is alone
        self.assertIn("One Supplier", [s["name_en"] for s in r.json()["suppliers"]])


if __name__ == "__main__":
    unittest.main()
