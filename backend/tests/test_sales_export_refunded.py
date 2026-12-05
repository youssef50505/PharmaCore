"""#1200: the sales export lists an invoice that was refunded in full, because the ledger counts a sale on
the day it was made whether or not it was refunded later. The day's gross and invoice count must tie to
accounting.sale_effects, the Status column must say refunded, and Net of returns must land it at 0.00.
Isolated temporary SQLite DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salesref_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Sale, SaleReturn, User  # noqa: E402
from app.modules.finance.accounting import sale_effects  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

DAY = date(2021, 5, 4)


class SalesExportRefundedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            kept = Sale(invoice_number="REF-KEPT", branch_id=br.id, cashier_id=admin.id, subtotal=200,
                        total_amount=200.0, total_cost=120, status="completed",
                        created_at=datetime(2021, 5, 4, 9, 0))
            gone = Sale(invoice_number="REF-GONE", branch_id=br.id, cashier_id=admin.id, subtotal=100,
                        total_amount=100.0, total_cost=60, status="refunded",
                        created_at=datetime(2021, 5, 4, 10, 0))
            db.add_all([kept, gone])
            db.flush()
            # the whole line came back the same day, so the invoice is refunded but still a sale of that day
            db.add(SaleReturn(sale_id=gone.id, branch_id=br.id, user_id=admin.id, refund_method="cash",
                              refund_amount=100.0, created_at=datetime(2021, 5, 4, 11, 0)))
            db.commit()
            cls.branch_id = br.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        export_guard.reset()

    def grid(self, lang="en"):
        r = self.c.get(f"/api/reports/export?report_type=sales&fmt=xlsx&lang={lang}"
                       f"&date_from={DAY.isoformat()}&date_to={DAY.isoformat()}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))

    def ledger_gross(self):
        db = SessionLocal()
        try:
            rows = sale_effects(db, datetime.combine(DAY, datetime.min.time()),
                                datetime(2021, 5, 5, 0, 0), self.branch_id)
            return sum(r["total"] for r in rows if r["sign"] > 0), sum(r["count"] for r in rows if r["sign"] > 0)
        finally:
            db.close()

    def test_refunded_invoice_is_listed_and_the_day_ties_to_the_ledger(self):
        rows = self.grid()
        by_inv = {r[0]: r for r in rows[1:] if r and str(r[0]).startswith("REF-")}
        self.assertIn("REF-GONE", by_inv, "the refunded invoice is missing from its own sale day")
        self.assertEqual(by_inv["REF-GONE"][8], "refunded")          # Status says so
        self.assertAlmostEqual(by_inv["REF-GONE"][7], 0.0, places=2)  # Net of returns lands at 0.00
        self.assertEqual(by_inv["REF-KEPT"][8], "completed")
        self.assertAlmostEqual(by_inv["REF-GONE"][4], 100.0, places=2)  # gross stays gross

        total = next(r for r in rows if r and r[0] == "TOTAL")
        gross, count = self.ledger_gross()
        self.assertAlmostEqual(total[4], float(gross), places=2)
        self.assertEqual(str(total[1]).split()[0], str(count))

    def test_arabic_status_says_returned(self):
        ar = self.grid("ar")
        by_inv = {r[0]: r for r in ar[1:] if r and str(r[0]).startswith("REF-")}
        self.assertEqual(by_inv["REF-GONE"][8], "مرتجعة")


if __name__ == "__main__":
    unittest.main()
