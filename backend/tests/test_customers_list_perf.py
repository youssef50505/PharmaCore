"""Customers list: totals come from one grouped query (no per-customer queries) and the list pages. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

N = 40


class CustomersListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            u = db.query(User).filter(User.username == "admin").first()
            db.query(Sale).update({Sale.customer_id: None})
            db.query(Customer).delete()
            for i in range(N):
                db.add(Customer(name_en=f"Cust {i:03d}", name_ar="", phone=f"0100000{i:04d}"))
            db.flush()
            cs = db.query(Customer).order_by(Customer.id).all()
            cls.first_id = cs[0].id
            for k in range(3):
                db.add(Sale(invoice_number=f"CP-{k}", branch_id=u.branch_id, cashier_id=u.id, customer_id=cls.first_id, subtotal=100, total_amount=100,
                            amount_paid=100, payment_method="cash", status="completed"))
            db.add(Sale(invoice_number="CP-R", branch_id=u.branch_id, cashier_id=u.id, customer_id=cls.first_id, subtotal=999, total_amount=999,
                        amount_paid=999, payment_method="cash", status="refunded"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_totals_are_right_and_refunded_sales_do_not_count(self):
        rows = self.c.get("/api/customers", headers=self.h).json()
        r0 = next(r for r in rows if r["id"] == self.first_id)
        self.assertEqual((r0["total_orders"], r0["total_spent"]), (3, 300.0))
        self.assertTrue(all(r["total_orders"] == 0 for r in rows if r["id"] != self.first_id))

    def test_query_count_does_not_grow_with_customers(self):
        counts = []
        for lim in (5, N):  # chunked at 500 customers per grouped query, so 5 and 40 use the same count
            n = {"v": 0}

            def cnt(*a, **k):
                n["v"] += 1
            event.listen(engine, "before_cursor_execute", cnt)
            try:
                r = self.c.get(f"/api/customers?limit={lim}", headers=self.h)
            finally:
                event.remove(engine, "before_cursor_execute", cnt)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(len(r.json()), lim)
            counts.append(n["v"])
        self.assertEqual(counts[0], counts[1], counts)

    def test_pagination_is_stable_and_capped(self):
        full = [r["id"] for r in self.c.get("/api/customers?limit=1000", headers=self.h).json()]
        self.assertEqual(len(full), N)
        p1 = [r["id"] for r in self.c.get("/api/customers?limit=15&offset=0", headers=self.h).json()]
        p2 = [r["id"] for r in self.c.get("/api/customers?limit=15&offset=15", headers=self.h).json()]
        p3 = [r["id"] for r in self.c.get("/api/customers?limit=15&offset=30", headers=self.h).json()]
        self.assertEqual(p1 + p2 + p3, full)
        self.assertEqual(self.c.get("/api/customers?limit=1001", headers=self.h).status_code, 422)


if __name__ == "__main__":
    unittest.main()
