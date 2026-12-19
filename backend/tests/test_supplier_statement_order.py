"""The supplier statement is read against the calendar, so its lines have to be in date order.

The sheet is handed to a supplier who reconciles it against their own ledger, which is kept by document date. The
statement's orders were ordered by `created_at`, the moment the row was typed into this program, while the column it
prints is `order_date`. A backdated order entered yesterday therefore printed above an order dated later, and the
supplier's own sheet and ours disagreed on the sequence of the same documents.

The order list screen already orders by date (`suppliers_service.py`, the `/purchase-orders` query). This pins the
statement to the same order, so the paper and the screen name the documents in the same sequence.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sup_order_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'order.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import PurchaseOrder, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

D = Decimal


class SupplierStatementOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            today = clock.today()
            sup = Supplier(name_en="Order Supplier", name_ar="مورد ترتيب الكشف", payment_terms="Net 30",
                           balance_due=D("0"), is_active=True)
            db.add(sup)
            db.commit()
            cls.supplier_id = sup.id
            # the two rows are inverted on purpose: the newer document was typed first, the older one typed later
            db.add(PurchaseOrder(po_number="PO-ORD-NEW", supplier_id=sup.id, branch_id=1, status="received",
                                 total_amount=D("200.00"), paid_amount=D("0"), tax_amount=D("0"),
                                 order_date=today - timedelta(days=2), received_date=today - timedelta(days=2),
                                 created_by=1, created_at=now - timedelta(days=5)))
            db.add(PurchaseOrder(po_number="PO-ORD-OLD", supplier_id=sup.id, branch_id=1, status="received",
                                 total_amount=D("100.00"), paid_amount=D("0"), tax_amount=D("0"),
                                 order_date=today - timedelta(days=10), received_date=today - timedelta(days=10),
                                 created_by=1, created_at=now - timedelta(days=1)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_the_statement_lists_orders_newest_document_first(self):
        r = self.c.get(f"/api/suppliers/{self.supplier_id}/statement", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        orders = r.json()["purchase_orders"]
        self.assertEqual([o["po_number"] for o in orders], ["PO-ORD-NEW", "PO-ORD-OLD"],
                         "the statement printed the order the rows were created in, not the order of their dates")


if __name__ == "__main__":
    unittest.main()
