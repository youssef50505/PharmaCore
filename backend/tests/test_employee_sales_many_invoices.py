"""employee-sales must not send one bound value per invoice: SQLite refuses more than 32,766 of them."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_empsales_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'empsales.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import insert  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Sale, SaleReturn, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class EmployeeSalesManyInvoices(unittest.TestCase):
    def test_more_completed_invoices_than_sqlite_bind_limit(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            branch = db.query(Branch.id).first()[0]
            admin = db.query(User).filter(User.username == "admin").first().id
        now = datetime.combine(clock.today(), datetime.min.time())
        n = 33_000
        with engine.begin() as conn:
            conn.execute(insert(Sale.__table__), [
                {"invoice_number": f"EMP-{i}", "branch_id": branch, "cashier_id": admin, "subtotal": 10, "total_amount": 10,
                 "total_cost": 5, "amount_paid": 10, "payment_method": "cash", "status": "completed", "created_at": now}
                for i in range(1, n + 1)])
        with SessionLocal() as db:
            first = db.query(Sale.id).filter(Sale.invoice_number == "EMP-1").first()[0]
            db.add(SaleReturn(sale_id=first, branch_id=branch, user_id=admin, refund_amount=4))
            db.commit()
        c = TestClient(app)
        tok = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        r = c.get("/api/reports/employee-sales", headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text[:300])
        emp = next(e for e in r.json()["employees"] if e["user_id"] == admin)
        self.assertGreaterEqual(emp["transactions"], n)  # plus the demo seed invoices
        self.assertEqual(emp["refunds_count"], 1)


if __name__ == "__main__":
    unittest.main()
