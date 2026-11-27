"""End-to-end smoke of the main flows against a real PostgreSQL database.

Opt-in: set PHARMACORE_TEST_PG to a scratch Postgres URL (same convention as
tests/test_backup_postgres.py), e.g.

    PHARMACORE_TEST_PG=postgresql+psycopg2://postgres@localhost:55432/pharmacore_smoke \
        python -m pytest tests/test_smoke_postgres.py -q

The database is dropped and recreated on every run; never point this at real data.
Covers: login, shift open, cash sale (FEFO stock decrement), shift close,
payroll month report, and a real pg_dump backup + listing.
"""
import os
import sys
import unittest
from datetime import date
from pathlib import Path

PG_URL = os.environ.get("PHARMACORE_TEST_PG")
if PG_URL:
    os.environ["DATABASE_URL"] = PG_URL
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


@unittest.skipUnless(PG_URL, "set PHARMACORE_TEST_PG to a scratch postgres URL")
class PostgresSmoke(unittest.TestCase):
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
        cls.h = {}
        for role, (un, pw) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": un, "password": pw}, headers={"X-Device-Id": "smoke1"})
            assert r.status_code == 200, (role, r.text)
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}", "X-Device-Id": "smoke1"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_main_flows(self):
        c, h = self.c, self.h

        # 1) open a shift
        r = c.post("/api/shifts/open", json={"opening_cash": 100}, headers=h["shift"])
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]

        # 2) cash sale of one unit of any in-stock medicine
        meds = c.get("/api/medicines", headers=h["admin"]).json()
        rows = meds if isinstance(meds, list) else meds.get("items", meds.get("medicines", []))
        med = next(m for m in rows if (m.get("available_quantity") or 0) > 0 and (m.get("selling_price") or 0) > 0)
        price = float(med["selling_price"])
        r = c.post("/api/sales", json={
            "branch_id": 1,
            "items": [{"medicine_id": med["id"], "quantity": 1}],
            "payment_method": "cash",
            "amount_paid": price,
        }, headers=h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(float(sale["total_amount"]), price)

        # 3) close the shift
        r = c.post(f"/api/shifts/{shift_id}/close", json={"counted_cash": 100 + price}, headers=h["shift"])
        self.assertEqual(r.status_code, 200, r.text)

        # 4) payroll month report is computable for the admin
        month = clock.today().strftime("%Y-%m")
        r = c.get(f"/api/attendance/report?month={month}", headers=h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("employees", r.json())

        # 5) real pg_dump backup is created and listed
        r = c.post("/api/security/backup", headers=h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        r = c.get("/api/security/backups", headers=h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        names = [b["filename"] if isinstance(b, dict) else b for b in (body if isinstance(body, list) else body.get("backups", []))]
        self.assertTrue(names, "backup listing is empty after create")


if __name__ == "__main__":
    unittest.main()
