"""Reports export must not leak profit or purchase cost to roles that cannot see profit.

The docs (roles-and-permissions): profit, cost and stock value are owner-only (see_profit).
The analytics endpoint already strips them; the export endpoint printed them for any
pharmacist / inventory_manager. Tests written failing first.
"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_export_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'export.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import header_row_index  # noqa: E402


class ExportLeakTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.tok = {}
        for u, p in (("admin", "admin123"), ("pharmacist", "pharma123"), ("inventory", "inv123")):
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (u, r.text)
            cls.tok[u] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def xlsx_rows(self, user, report_type):
        r = self.client.get(f"/api/reports/export?report_type={report_type}&fmt=xlsx", headers=self.tok[user])
        self.assertEqual(r.status_code, 200, r.text)
        ws = load_workbook(io.BytesIO(r.content)).active
        rows = [[c.value for c in row] for row in ws.iter_rows()]
        return rows[header_row_index(rows):]  # drop the title block above the header row

    def test_sales_export_hides_profit_from_pharmacist(self):
        rows = self.xlsx_rows("pharmacist", "sales")
        header = rows[0]
        joined = " ".join(str(h) for h in header)
        self.assertNotIn("Profit", joined, f"pharmacist sales export leaks profit: {header}")

    def test_sales_export_keeps_profit_for_owner(self):
        rows = self.xlsx_rows("admin", "sales")
        header = rows[0]
        self.assertTrue(any("Profit" in str(h) for h in header), f"owner lost the profit column: {header}")

    def test_inventory_export_hides_cost_from_inventory_manager(self):
        rows = self.xlsx_rows("inventory", "inventory")
        header = rows[0]
        joined = " ".join(str(h) for h in header)
        self.assertNotIn("Cost", joined, f"inventory export leaks purchase cost: {header}")

    def test_low_stock_export_hides_purchase_price_from_pharmacist(self):
        rows = self.xlsx_rows("pharmacist", "low_stock")
        header = rows[0]
        joined = " ".join(str(h) for h in header)
        self.assertNotIn("Purchase Price", joined, f"low_stock export leaks purchase price: {header}")

    def test_expired_export_hides_cost_value_from_pharmacist(self):
        rows = self.xlsx_rows("pharmacist", "expired")
        header = rows[0]
        joined = " ".join(str(h) for h in header)
        self.assertNotIn("Cost", joined, f"expired export leaks cost value: {header}")

    def test_financial_export_stays_owner_only(self):
        r = self.client.get("/api/reports/export?report_type=financial&fmt=xlsx", headers=self.tok["pharmacist"])
        self.assertEqual(r.status_code, 403, r.text)

    def test_export_still_works_as_pdf(self):
        r = self.client.get("/api/reports/export?report_type=sales&fmt=pdf", headers=self.tok["pharmacist"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.content.startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
