"""The refill radar must not load a customer's whole sales history to find the latest sale.

A chronic customer can have years of completed sales; loading all of them (with their items) into the
session just to keep the newest row grows without bound. The pick must happen in SQL, so the session
tracks one sale per due customer however long the history gets. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_srperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'srperf.db').as_posix()}"
os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
os.environ.setdefault("PHARMACORE_ADMIN_PASSWORD", "admin123")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Customer, Medicine, Sale, SaleItem, User  # noqa: E402
from app.models.base import local_now  # noqa: E402
from app.modules.inventory import shortage_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RefillRadarLoadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
            admin = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).first()
            cust = Customer(
                name_en="Chronic Patient",
                name_ar="مريض مزمن",
                phone="01055500101",
                next_refill_date=clock.today() - timedelta(days=2),
                is_active=True,
            )
            db.add(cust)
            db.flush()
            cls.customer_id = cust.id
            # 40 historical sales of 2 items each; only the newest should ever reach the session
            newest = None
            for i in range(40):
                s = Sale(
                    invoice_number=f"INV-HIST-{i:03d}",
                    branch_id=cls.branch_id,
                    customer_id=cust.id,
                    cashier_id=admin.id,
                    subtotal=25.0,
                    total_amount=25.0,
                    amount_paid=25.0,
                    status="completed",
                    created_at=local_now() - timedelta(days=40 - i),
                )
                db.add(s)
                db.flush()
                for k in range(2):
                    db.add(
                        SaleItem(
                            sale_id=s.id,
                            medicine_id=med.id,
                            medicine_name_en=med.name_en,
                            medicine_name_ar=med.name_ar,
                            quantity=1,
                            unit="box",
                            unit_price=25.0,
                            line_total=25.0,
                        )
                    )
                newest = s
            cls.newest_sale_id = newest.id
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_latest_sale_picked_in_sql_not_by_loading_history(self):
        statements = []

        def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            event.listen(engine, "before_cursor_execute", capture)
            try:
                out = shortage_service.list_refills_due(db, admin, 7, None)
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            row = next(i for i in out["items"] if i["customer_id"] == self.customer_id)
            self.assertEqual(row["last_sale_id"], self.newest_sale_id)
            self.assertEqual(len(row["last_medicines"]), 2)
            # the latest-sale pick must run inside the database (a row_number window over the
            # customer's sales); a version that loads the full history and keeps the newest row
            # in Python issues no such statement and loads 40 sales + 80 item rows for this
            # customer alone, growing without bound
            self.assertTrue(
                any("row_number" in st.lower() for st in statements),
                "refill radar must pick the latest sale per customer with a SQL window, "
                "not by loading the sales history",
            )
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
