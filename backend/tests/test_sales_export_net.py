"""Sales export: the gross Total column is untouched and a Net-of-returns column shows what remains of each
invoice after its returns, so the sheet reconciles with the P&L's net revenue. Isolated temporary SQLite DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salesnet_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sn.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Sale, SaleReturn, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import header_row_index, login_headers  # noqa: E402


class SalesExportNetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            s1 = Sale(invoice_number="NET-1", branch_id=br.id, cashier_id=admin.id, subtotal=100, total_amount=100.0,
                      total_cost=60, status="completed", created_at=datetime(2020, 3, 10, 9, 0))
            s2 = Sale(invoice_number="NET-2", branch_id=br.id, cashier_id=admin.id, subtotal=50, total_amount=50.0,
                      total_cost=20, status="completed", created_at=datetime(2020, 3, 10, 10, 0))
            db.add_all([s1, s2])
            db.flush()
            db.add(SaleReturn(sale_id=s1.id, branch_id=br.id, user_id=admin.id, refund_method="cash",
                              refund_amount=30.0, created_at=datetime(2020, 3, 11, 9, 0)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        export_guard.reset()

    def grid(self, role, extra=""):
        r = self.c.get(f"/api/reports/export?report_type=sales&fmt=xlsx{extra}", headers=self.h[role])
        self.assertEqual(r.status_code, 200, r.text)
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        return rows[header_row_index(rows):]  # drop the title block above the header row

    def test_gross_untouched_and_net_column_subtracts_returns(self):
        rows = self.grid("admin", "&lang=en&date_from=2020-03-01&date_to=2020-03-31")
        header = rows[0]
        self.assertEqual(header[4], "Total (EGP)")
        self.assertEqual(header[7], "Invoice net of returns (EGP)")
        by_inv = {r[0]: r for r in rows[1:] if r and str(r[0]).startswith("NET-")}
        self.assertAlmostEqual(by_inv["NET-1"][4], 100.0, places=2)  # gross stays gross
        self.assertAlmostEqual(by_inv["NET-1"][7], 70.0, places=2)   # 100 - the 30 return (made a day later, still nets)
        self.assertAlmostEqual(by_inv["NET-2"][7], 50.0, places=2)   # no returns: net equals gross
        total = next(r for r in rows if r and r[0] == "TOTAL")
        self.assertAlmostEqual(total[4], 150.0, places=2)
        self.assertAlmostEqual(total[7], 120.0, places=2)  # the figure that reconciles with net revenue

    def test_arabic_header_and_profit_hidden_role_keeps_net(self):
        ar = self.grid("admin", "&lang=ar&date_from=2020-03-01&date_to=2020-03-31")
        self.assertIn("صافي الفاتورة بعد المرتجعات (ج.م)", ar[0])
        ph = self.grid("pharm", "&lang=en&date_from=2020-03-01&date_to=2020-03-31")
        self.assertEqual(len(ph[0]), 7)  # Profit hidden, Net of returns still there
        self.assertIn("Invoice net of returns (EGP)", ph[0])
        self.assertFalse(any("Profit" in str(h) for h in ph[0]))


if __name__ == "__main__":
    unittest.main()
