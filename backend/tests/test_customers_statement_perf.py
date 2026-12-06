"""Customer statement and list under load: the statement is built once, its queries do not grow with the number of
credit sales, and a customer with more than one chunk of credit sales still gets a correct statement. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stmtperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, PartyOpeningBalance, Sale, SaleReturn, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StatementPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.u = db.query(User).filter(User.username == "admin").first().id
            cls.branch = db.query(User).filter(User.username == "admin").first().branch_id
            db.query(Sale).update({Sale.customer_id: None})
            # The seed records the demo customers' opening debt as party opening rows, and the statement shows that
            # row. Deleting the customers has to take their opening rows with them: SQLite hands the two new rows the
            # ids the demo ones had, and the old debt would then show up on a card that never carried it.
            db.query(PartyOpeningBalance).delete()
            db.query(Customer).delete()
            for name in ("Small", "Big"):
                db.add(Customer(name_en=name, name_ar="", phone="01" + str(abs(hash(name)))[:9].zfill(9)))
            db.commit()
            cls.small, cls.big = [c.id for c in db.query(Customer).order_by(Customer.id)]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def add_sales(self, cust, n, tag):
        db = SessionLocal()
        try:
            for k in range(n):
                db.add(Sale(invoice_number=f"{tag}-{k}", branch_id=self.branch, cashier_id=self.u, customer_id=cust, subtotal=10, total_amount=10,
                            amount_paid=0, payment_method="credit", status="completed"))
            db.commit()
            return [s.id for s in db.query(Sale).filter(Sale.customer_id == cust).order_by(Sale.id)]
        finally:
            db.close()

    def count_queries(self, url):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(url, headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text)
        return n["v"], r.json()

    def test_statement_query_count_is_constant_and_balanced_past_one_chunk(self):
        self.add_sales(self.small, 3, "S")
        ids = self.add_sales(self.big, 1100, "B")
        db = SessionLocal()
        try:
            for sid in ids[:5] + ids[-3:]:  # returns on sales in the first and the last chunk
                db.add(SaleReturn(sale_id=sid, branch_id=self.branch, user_id=self.u, refund_amount=4, reason="t"))
            db.commit()
        finally:
            db.close()
        q_small, s_small = self.count_queries(f"/api/customers/{self.small}/statement")
        q_big, s_big = self.count_queries(f"/api/customers/{self.big}/statement")
        self.assertLessEqual(q_big, q_small + 2, (q_small, q_big))  # only the 500-id chunks add a query each, never one per sale
        self.assertLessEqual(q_big, 12)
        self.assertEqual(len(s_small["lines"]), 3)
        self.assertGreaterEqual(len(s_big["lines"]), 1100)
        self.assertAlmostEqual(s_big["closing_balance"], 1100 * 10 - 8 * 4, places=2)
        self.assertEqual(sum(1 for l in s_big["lines"] if l["type"] == "return"), 8)
        self.assertAlmostEqual(s_big["closing_balance"], s_big["lines"][-1]["balance"], places=2)

    def test_statement_reads_movements_once(self):
        from app.modules.customers import account_service
        calls = {"n": 0}
        real = account_service._movements

        def spy(*a, **k):
            calls["n"] += 1
            return real(*a, **k)
        account_service._movements = spy
        try:
            r = self.c.get(f"/api/customers/{self.small}/statement", headers=self.h)
        finally:
            account_service._movements = real
        self.assertEqual(r.status_code, 200)
        self.assertEqual(calls["n"], 1)

    def test_search_query_count_does_not_grow_with_matches(self):
        q1, r1 = self.count_queries("/api/customers?search=Small")
        q2, r2 = self.count_queries("/api/customers?search=a&limit=50")
        self.assertEqual(q1, q2)
        self.assertTrue(any(r["name_en"] == "Small" for r in r1))

    def test_purchases_is_capped_and_single_pass(self):
        db = SessionLocal()
        try:
            c = Customer(name_en="Buyer", name_ar="", phone="0155555555")
            db.add(c)
            db.commit()
            cid = c.id
        finally:
            db.close()
        self.add_sales(cid, 45, "P")
        q, rows = self.count_queries(f"/api/customers/{cid}/purchases")
        self.assertEqual(len(rows), 30)
        self.assertLessEqual(q, 6)


if __name__ == "__main__":
    unittest.main()
