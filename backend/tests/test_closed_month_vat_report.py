"""A closed month's VAT report reports what it was closed with.

The report is filed with the tax authority. It used to be recomputed from the movements on every read, so a code fix
(the supplier credit-note tax in #1878) or a row that landed on the month afterwards changed a figure that had already
been filed, and nobody could say why March's number moved. The close now keeps the report's figures, the report reads
them back, and anything the live movements say differently is named in `after_close` instead of silently replacing them.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closed_vat_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'vat.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, PurchaseOrder, PurchaseOrderItem, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ClosedMonthVatReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
            cls.supplier_id = db.query(Supplier).order_by(Supplier.id).first().id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        last_day = clock.today().replace(day=1) - timedelta(days=1)
        cls.month = last_day.strftime("%Y-%m")
        cls.day = last_day.replace(day=10)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def po(self, number, tax):
        """A received order on the closed month's own dates: the report's input VAT counts it on that day.

        The order carries one line and all of it arrived: since #1878 the order's VAT follows the goods received
        (`tax x received / ordered`), so an order with no lines carries no input VAT at all.
        """
        db = SessionLocal()
        try:
            po = PurchaseOrder(po_number=number, supplier_id=self.supplier_id, branch_id=self.branch_id,
                               status="received", total_amount=1000.0, tax_amount=tax, paid_amount=0.0,
                               order_date=self.day, received_date=self.day, created_by=self.admin_id)
            db.add(po)
            db.flush()
            med_id = db.query(Medicine).order_by(Medicine.id).first().id
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=med_id, quantity_ordered=10,
                                     quantity_received=10, unit_cost=100.0))
            db.commit()
        finally:
            db.close()

    def report(self):
        r = self.c.get(f"/api/reports/vat?month={self.month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.json()

    def test_a_closed_month_keeps_the_figures_it_was_closed_with(self):
        self.po("PO-CLOSED-1", 50.0)
        before = self.report()
        self.assertEqual(before["input_vat"], 50.0, before)
        closed = self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={"note": "filed"})
        self.assertEqual(closed.status_code, 200, closed.text[:300])
        self.assertEqual(closed.json()["summary"]["vat"]["input_vat"], 50.0, closed.json()["summary"])

        # a row that lands on the closed month afterwards: the live report would now say 75
        self.po("PO-CLOSED-2", 25.0)
        after = self.report()
        self.assertEqual(after["input_vat"], 50.0, "the filed figure moved")
        self.assertTrue(after.get("closed"), after)
        self.assertEqual(after["after_close"], {"input_vat": 25.0, "net_vat_payable": -25.0}, after)

    def test_reopening_the_month_goes_back_to_the_live_figures(self):
        reopened = self.c.post(f"/api/ledger/periods/{self.month}/reopen", headers=self.h, json={"reason": "checking"})
        self.assertEqual(reopened.status_code, 200, reopened.text[:300])
        live = self.report()
        self.assertEqual(live["input_vat"], 75.0, live)
        self.assertNotIn("closed", live)
        self.assertNotIn("after_close", live)


if __name__ == "__main__":
    unittest.main()
