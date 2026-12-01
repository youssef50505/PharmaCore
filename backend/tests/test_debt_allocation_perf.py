"""Debt-payment allocation (the paid-then-returned split): the query count must not grow with the customer's
sales. A return or refund on a long-standing credit customer reads his sales, his returns and his payments in a
constant number of queries, not one per invoice. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_allocperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Customer, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import debt_paid_allocation  # noqa: E402


class DebtAllocationPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cust = Customer(name_en="Long Standing", name_ar="قديم", phone="01000000076")
            db.add(cust)
            db.commit()
            cls.cust_id = cust.id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    seq = 0

    def add_credit_sales(self, n):
        with SessionLocal() as db:
            last = None
            for i in range(n):
                type(self).seq += 1
                last = Sale(invoice_number=f"AP-{type(self).seq:05d}", branch_id=1,
                            cashier_id=self.admin_id, customer_id=self.cust_id, subtotal=100, total_amount=100,
                            amount_paid=0, payment_method="credit", status="completed", created_at=clock.now())
                db.add(last)
                db.flush()
            db.commit()
            return last.id

    def alloc_queries(self, sale_id):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1

        event.listen(engine, "before_cursor_execute", cnt)
        try:
            with SessionLocal() as db:
                debt_paid_allocation(db, db.get(Sale, sale_id))
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        return n["v"]

    def test_allocation_is_flat_in_the_customers_sales(self):
        sid = self.add_credit_sales(2)
        c1 = self.alloc_queries(sid)
        sid = self.add_credit_sales(20)
        c2 = self.alloc_queries(sid)
        self.assertEqual(c1, c2, f"queries grew with the customer's sales: {c1} vs {c2}")


if __name__ == "__main__":
    unittest.main()
