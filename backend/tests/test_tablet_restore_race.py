"""Tablet-unit restores must be computed from the batch row read under the row lock: a sale, receipt or count
committed on another worker between the transaction's snapshot and the restore's write-back must never be
overwritten. restore_tablets computes ABSOLUTE quantity/loose_units from whatever the ORM read, so a stale
cached row silently invents or destroys boxes when the loose count rolls over.
The fix is FOR UPDATE + populate_existing at each restore read (returns, no-invoice return invoices, sale
refunds); these tests preload a stale batch into the session's identity map, change it from another session,
then run the operation - the fresh row must drive the math. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tabrace_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tabrace.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import update  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos import returns_service, sales_service  # noqa: E402
from app.schemas.sales_customers import ReturnInvoiceCreate, ReturnInvoiceLine  # noqa: E402

EXPIRY = clock.today() + timedelta(days=365)
TPB = 10  # 2 strips x 5 tablets


class TabletRestoreRace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch.id).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch_id, "opening_cash": 0})
        assert r.status_code == 200, r.text
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk_stock(self, boxes, loose):
        """A medicine (tpb 10) and one batch with the given boxes/loose, in the seeded branch."""
        type(self).n += 1  # class counter: self.n += 1 would shadow on the instance and collide across tests
        db = SessionLocal()
        try:
            m = Medicine(name_en=f"TabRace {self.n}", name_ar=f"دواء {self.n}", barcode=f"TABRACE-{self.n}",
                         category="x", dosage_form="Tablet", purchase_price=10.0, selling_price=20.0, min_stock=1,
                         strips_per_box=2, tablets_per_strip=5)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"TB-{self.n}",
                              expiry_date=EXPIRY, quantity=boxes, loose_units=loose, initial_quantity=boxes,
                              purchase_price=10.0, selling_price=20.0, status="active")
            db.add(b)
            db.commit()
            return m.id, b.id
        finally:
            db.close()

    def other_worker_sets(self, bid, boxes, loose):
        """Another worker commits a stock change after our session already read the batch."""
        db = SessionLocal()
        try:
            db.execute(update(MedicineBatch).where(MedicineBatch.id == bid).values(quantity=boxes, loose_units=loose))
            db.commit()
        finally:
            db.close()

    def session_with_stale_batch(self, bid):
        s1 = SessionLocal()
        batch = s1.get(MedicineBatch, bid)  # the operating transaction's early read, now stale after other_worker_sets
        admin = s1.query(User).filter(User.username == "admin").first()
        # the identity map is WEAK: without a strong reference the stale object is garbage-collected and the
        # next query silently loads the fresh row, hiding the race these tests exist to pin
        s1._stale_batch = batch
        return s1, admin

    def row(self, bid):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, bid)
            return b.quantity, b.loose_units
        finally:
            db.close()

    def sell(self, med_id, qty, unit):
        r = self.c.post("/api/sales", headers=self.h,
                        json={"branch_id": self.branch_id, "items": [{"medicine_id": med_id, "quantity": qty, "unit": unit}],
                              "payment_method": "cash", "amount_paid": 1000})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def test_return_of_sale_item_uses_the_fresh_row(self):
        med_id, bid = self.mk_stock(5, 9)
        s1, _ = self.session_with_stale_batch(bid)  # cached 5 boxes 9 loose
        self.other_worker_sets(bid, 3, 9)  # another terminal sold 20 tablets meanwhile
        it = SimpleNamespace(batch_id=bid, medicine_id=med_id, unit="tablet")
        try:
            returns_service._put_sale_item_back(s1, it, 2)  # customer hands back 2 tablets
            s1.commit()
        finally:
            s1.close()
        # fresh math: 39 + 2 = 41 tablets -> 4 boxes 1 loose; the stale read would write 6 boxes 1 loose
        self.assertEqual(self.row(bid), (4, 1))

    def test_sale_refund_uses_the_fresh_row(self):
        med_id, bid = self.mk_stock(6, 0)
        sale_id = self.sell(med_id, 2, "tablet")  # batch now 5 boxes 8 loose
        self.assertEqual(self.row(bid), (5, 8))
        s1, admin = self.session_with_stale_batch(bid)  # cached 5/8
        self.other_worker_sets(bid, 4, 8)  # another terminal sold 10 tablets meanwhile
        try:
            sales_service.refund_sale(sale_id, s1, admin)
            s1.commit()
        finally:
            s1.close()
        # the restore rolls a box (48 + 2 = 50 tablets), so the stale read would also clobber quantity:
        # fresh math -> 5 boxes 0 loose; stale math (58 + 2) -> 6 boxes 0 loose
        self.assertEqual(self.row(bid), (5, 0))

    def test_return_invoice_tablet_line_uses_the_fresh_row(self):
        med_id, bid = self.mk_stock(5, 9)
        self.sell(med_id, 1, "box")  # allowance for the no-invoice return; batch now 4 boxes 9 loose
        self.assertEqual(self.row(bid), (4, 9))
        s1, admin = self.session_with_stale_batch(bid)  # cached 4/9
        self.other_worker_sets(bid, 2, 9)  # another terminal sold 20 tablets meanwhile
        payload = ReturnInvoiceCreate(branch_id=self.branch_id, refund_method="cash",
                                      items=[ReturnInvoiceLine(medicine_id=med_id, quantity=2, unit="tablet", batch_id=bid)])
        try:
            returns_service.create_return_invoice(s1, admin, payload)
            s1.commit()
        finally:
            s1.close()
        # fresh math: 29 + 2 = 31 -> 3 boxes 1 loose; the stale read would write 5 boxes 1 loose
        self.assertEqual(self.row(bid), (3, 1))

    def test_return_invoice_box_line_uses_the_fresh_row(self):
        med_id, bid = self.mk_stock(5, 9)
        self.sell(med_id, 2, "box")  # allowance; batch now 3 boxes 9 loose
        self.assertEqual(self.row(bid), (3, 9))
        s1, admin = self.session_with_stale_batch(bid)  # cached 3/9
        self.other_worker_sets(bid, 2, 9)  # another terminal sold a box meanwhile
        payload = ReturnInvoiceCreate(branch_id=self.branch_id, refund_method="cash",
                                      items=[ReturnInvoiceLine(medicine_id=med_id, quantity=1, unit="box", batch_id=bid)])
        try:
            returns_service.create_return_invoice(s1, admin, payload)
            s1.commit()
        finally:
            s1.close()
        # fresh math: 2 + 1 = 3 boxes; the stale read would write 4 boxes
        self.assertEqual(self.row(bid), (3, 9))


if __name__ == "__main__":
    unittest.main()
