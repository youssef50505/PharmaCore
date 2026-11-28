"""Sales export must cover the period asked for, not just the latest 200 sales, and end with a total row. Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salesexp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'se.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SalesExportPeriodTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            for i in range(250):  # March 2020: more than the old 200-row cap
                db.add(Sale(invoice_number=f"SE-M-{i}", branch_id=br.id, cashier_id=admin.id, subtotal=10, total_amount=10.10,
                            total_cost=6, status="completed", created_at=datetime(2020, 3, 1 + i % 28, 9, i % 60)))
            for i in range(5):  # outside the period, must not appear
                db.add(Sale(invoice_number=f"SE-A-{i}", branch_id=br.id, cashier_id=admin.id, subtotal=99, total_amount=99,
                            total_cost=1, status="completed", created_at=datetime(2020, 4, 2, 9, i)))
            db.add(Sale(invoice_number="SE-EDGE", branch_id=br.id, cashier_id=admin.id, subtotal=1, total_amount=1,
                        total_cost=0, status="completed", created_at=datetime(2020, 3, 31, 23, 59, 59)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sheet(self, extra=""):
        r = self.c.get(f"/api/reports/export?report_type=sales&fmt=xlsx&lang=en{extra}", headers=self.h)
        self.assertEqual(r.status_code, 200)
        return load_workbook(io.BytesIO(r.content)).active

    def test_period_filter_and_no_cap(self):
        ws = self.sheet("&date_from=2020-03-01&date_to=2020-03-31")
        inv = [ws.cell(row=i, column=1).value for i in range(2, ws.max_row + 1)]
        self.assertEqual(sum(1 for v in inv if str(v).startswith("SE-M-")), 250)
        self.assertIn("SE-EDGE", inv)  # last second of the last day is inside
        self.assertFalse(any(str(v).startswith("SE-A-") for v in inv))

    def test_total_row_matches_all_rows(self):
        ws = self.sheet("&date_from=2020-03-01&date_to=2020-03-31")
        last = ws.max_row
        self.assertEqual(ws.cell(row=last, column=1).value, "TOTAL")
        self.assertAlmostEqual(ws.cell(row=last, column=5).value, 250 * 10.10 + 1, places=2)
        self.assertAlmostEqual(ws.cell(row=last, column=6).value, 250 * 4.10 + 1, places=2)

    def test_bad_range_rejected(self):
        r = self.c.get("/api/reports/export?report_type=sales&date_from=2020-03-05&date_to=2020-03-01", headers=self.h)
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
