"""Audit log viewer API: branch filter and CSV/Excel export (admin only)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_audexp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'audexp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, User  # noqa: E402
from app.seed import seed_database  # noqa: E402


class AuditViewerTests(unittest.TestCase):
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
        for k, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[k] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _make_a_log(self):
        """A price change by the pharmacist creates an audit row."""
        db = SessionLocal()
        try:
            med = db.query(Medicine).first()
            mid, old = med.id, med.selling_price
        finally:
            db.close()
        r = self.c.put(f"/api/medicines/{mid}", json={"selling_price": old + 3}, headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 200, r.text)

    def test_branch_filter_scopes_by_actor_branch(self):
        self._make_a_log()
        db = SessionLocal()
        try:
            pharmacist = db.query(User).filter(User.username == "pharmacist").first()
            branch_id = pharmacist.branch_id
        finally:
            db.close()
        rows = self.c.get(f"/api/security/audit-logs?branch_id={branch_id}", headers=self.h["admin"]).json()
        self.assertGreaterEqual(len(rows), 1)
        self.assertTrue(all(r["username"] for r in rows))
        # A branch nobody belongs to yields nothing
        empty = self.c.get("/api/security/audit-logs?branch_id=99999", headers=self.h["admin"]).json()
        self.assertEqual(empty, [])

    def test_export_has_session_column_and_cashout_group(self):
        from app.security import log_audit
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "pharmacist").first()
            log_audit(db, "SHIFT_CASH_OUT_REQUESTED", "cash_out_request", "1", "waiting 500", user=u)
            log_audit(db, "SALE_COMPLETED", "sale", "9", "other", user=u)
            for a in ("SUPPLIER_RETURN", "ADVANCE_CREATED", "PAYROLL_BONUS_SET"):
                log_audit(db, a, "x", "1", "money row", user=u)
            db.commit()
        finally:
            db.close()
        csv = self.c.get("/api/security/audit-logs/export?fmt=csv&group=cashouts", headers=self.h["admin"]).content.decode("utf-8")
        self.assertIn('"IP","Session"', csv)
        self.assertIn("SHIFT_CASH_OUT_REQUESTED", csv)
        self.assertNotIn("SALE_COMPLETED", csv)
        money = self.c.get("/api/security/audit-logs/export?fmt=csv&group=money", headers=self.h["admin"]).content.decode("utf-8")
        for a in ("SUPPLIER_RETURN", "ADVANCE_CREATED", "PAYROLL_BONUS_SET"):
            self.assertIn(a, money)
        none_csv = self.c.get("/api/security/audit-logs/export?fmt=csv&session_id=999999", headers=self.h["admin"]).content.decode("utf-8")
        self.assertIn("No records found", none_csv)

    def test_export_csv_and_xlsx(self):
        self._make_a_log()
        csv = self.c.get("/api/security/audit-logs/export?fmt=csv", headers=self.h["admin"])
        self.assertEqual(csv.status_code, 200, csv.text)
        self.assertIn("text/csv", csv.headers["content-type"])
        self.assertIn('"Date","User","Action"', csv.content.decode("utf-8"))
        self.assertIn("MEDICINE_PRICE", csv.content.decode("utf-8"))

        xlsx = self.c.get("/api/security/audit-logs/export?fmt=xlsx&lang=ar", headers=self.h["admin"])
        self.assertEqual(xlsx.status_code, 200, xlsx.text)
        self.assertIn("spreadsheetml", xlsx.headers["content-type"])
        self.assertGreater(len(xlsx.content), 2000)

        # filters apply to the export too
        none_csv = self.c.get("/api/security/audit-logs/export?fmt=csv&username=nobody", headers=self.h["admin"])
        self.assertIn("No records found", none_csv.content.decode("utf-8"))

        # non-admin is rejected
        self.assertEqual(self.c.get("/api/security/audit-logs/export?fmt=csv", headers=self.h["pharmacist"]).status_code, 403)

    def test_existing_filters_still_work(self):
        self._make_a_log()
        logs = self.c.get("/api/security/audit-logs?group=prices", headers=self.h["admin"]).json()
        self.assertGreaterEqual(len(logs), 1)
        before = logs[-1]["id"]
        older = self.c.get(f"/api/security/audit-logs?before_id={before}", headers=self.h["admin"]).json()
        self.assertTrue(all(r["id"] < before for r in older))
        self.assertEqual(self.c.get("/api/security/audit-logs?severity=critical", headers=self.h["admin"]).json(), [])


if __name__ == "__main__":
    unittest.main()
