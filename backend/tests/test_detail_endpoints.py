"""One row by id: five routes that answered 405 now answer the row, or a real 404.

A detail screen has to show one medicine, customer, supplier, employee or insurance company. None of those
paths had a GET, so `GET /api/medicines/5` answered 405 "method not allowed" - which tells a client the verb
is wrong when the truth is that the route was never written, and gives it no way to tell a missing row from a
forbidden one. The page fell back to scanning the list to find one row.

Each of these now returns the same shape the list returns, and a missing id is a 404 with the entity's own
code. Every route is declared after the specific sub-paths it could otherwise swallow (`/barcode/{barcode}`,
`/export/csv`, `/recent`, `/merge/*`, `/payables-summary`, `/{id}/salary-history`, `/{id}/statement`), so the
tests below also assert those sub-paths still answer instead of being read as an id.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_detail_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'detail.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DetailEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = cls.login("admin", "admin123")

    @classmethod
    def login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def assert_404(self, r, code):
        self.assertEqual(r.status_code, 404, r.text)
        self.assertIn(code, r.text)

    # --- medicines ---------------------------------------------------------
    def test_a_medicine_can_be_read_by_id(self):
        rows = self.c.get("/api/medicines", headers=self.admin, params={"limit": 1}).json()
        self.assertTrue(rows, "the seed has no medicines")
        mid = rows[0]["id"]
        r = self.c.get(f"/api/medicines/{mid}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()
        self.assertEqual(row["id"], mid)
        self.assertEqual(row["name_en"], rows[0]["name_en"])
        self.assertIn("batches", row, "the detail row must carry the batches the list row carries")
        self.assert_404(self.c.get("/api/medicines/999999", headers=self.admin), "medicine_not_found")

    def test_the_barcode_lookup_still_wins_the_path(self):
        rows = self.c.get("/api/medicines", headers=self.admin, params={"limit": 1}).json()
        barcode = rows[0]["barcode"]
        r = self.c.get(f"/api/medicines/barcode/{barcode}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["barcode"], barcode)

    # --- customers ---------------------------------------------------------
    def test_a_customer_can_be_read_by_id(self):
        made = self.c.post("/api/customers", headers=self.admin,
                           json={"name_en": "Detail One", "phone": "01555123456", "address": "Cairo"}).json()
        r = self.c.get(f"/api/customers/{made['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name_en"], "Detail One")
        self.assertIn("debt_balance", r.json())
        self.assert_404(self.c.get("/api/customers/999999", headers=self.admin), "customer_not_found")

    def test_the_recent_strip_still_wins_the_path(self):
        self.assertEqual(self.c.get("/api/customers/recent", headers=self.admin).status_code, 200)

    # --- suppliers ---------------------------------------------------------
    def test_a_supplier_can_be_read_by_id(self):
        made = self.c.post("/api/suppliers", headers=self.admin,
                           json={"name_en": "Detail Supplier", "name_ar": "مورد التفاصيل"}).json()
        r = self.c.get(f"/api/suppliers/{made['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()
        self.assertEqual(row["name_en"], "Detail Supplier")
        self.assertIn("balance_due", row)
        self.assertIn("po_count", row)
        self.assert_404(self.c.get("/api/suppliers/999999", headers=self.admin), "supplier_not_found")

    def test_the_payables_summary_still_wins_the_path(self):
        self.assertEqual(self.c.get("/api/suppliers/payables-summary", headers=self.admin).status_code, 200)

    # --- employees ---------------------------------------------------------
    def test_an_employee_can_be_read_by_id(self):
        rows = self.c.get("/api/users", headers=self.admin).json()
        self.assertTrue(rows)
        uid = rows[0]["id"]
        r = self.c.get(f"/api/users/{uid}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["username"], rows[0]["username"])
        self.assert_404(self.c.get("/api/users/999999", headers=self.admin), "user_not_found")

    def test_the_salary_history_still_wins_the_path(self):
        uid = self.c.get("/api/users", headers=self.admin).json()[0]["id"]
        self.assertEqual(self.c.get(f"/api/users/{uid}/salary-history", headers=self.admin).status_code, 200)

    # --- insurance companies ----------------------------------------------
    def test_an_insurance_company_can_be_read_by_id(self):
        made = self.c.post("/api/insurance/companies", headers=self.admin,
                           json={"name_en": "Detail Insurer", "name_ar": "شركة التفاصيل"}).json()
        r = self.c.get(f"/api/insurance/companies/{made['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name_en"], "Detail Insurer")
        self.assert_404(self.c.get("/api/insurance/companies/999999", headers=self.admin),
                        "insurance_company_not_found")

    def test_the_company_statement_still_wins_the_path(self):
        cid = self.c.get("/api/insurance/companies", headers=self.admin).json()[0]["id"]
        self.assertEqual(self.c.get(f"/api/insurance/companies/{cid}/statement", headers=self.admin).status_code, 200)


if __name__ == "__main__":
    unittest.main()
