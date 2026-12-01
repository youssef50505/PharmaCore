"""Finance page deny paths leave an audit row.

The page touches money, so a refused write (or a cross-branch receipt peek) must be
visible in the audit log even though the API answer stays a plain 403/404 that leaks
nothing. The role/capability guards already log through log_denied; these tests pin the
same rule for the denies decided deeper in the services.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_findeny_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Expense, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def denied_rows():
    db = SessionLocal()
    try:
        return [(l.username, l.details) for l in db.query(AuditLog).filter(AuditLog.action == "ACCESS_DENIED").all()]
    finally:
        db.close()


class FinanceDenyAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            staff = db.query(User).filter(User.username == "inventory").first()  # pharmacist, Maadi branch
            staff.perm_allow = json.dumps(["finance"])  # the owner granted him the finance capability
            cls.main_branch = admin.branch_id
            cls.staff_branch = staff.branch_id
            exp = Expense(branch_id=cls.main_branch, category="rent", description="Main branch rent",
                          amount=100.0, payment_method="bank_transfer", recorded_by=admin.id)
            sale = Sale(invoice_number="INV-DENY-1", branch_id=cls.main_branch, cashier_id=admin.id,
                        subtotal=100.0, total_amount=100.0, payment_method="cash")
            db.add_all([exp, sale])
            db.commit()
            cls.expense_id = exp.id
            cls.sale_id = sale.id
        finally:
            db.close()
        assert cls.main_branch != cls.staff_branch
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.staff = login(cls.c, "inventory", "inv123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        sec.reset_denied_limiter()
        db = SessionLocal()
        db.query(AuditLog).filter(AuditLog.action == "ACCESS_DENIED").delete()
        db.commit()
        db.close()

    def payload(self):
        # his own branch in the body, so the router branch guard passes; the expense itself is another branch's
        return {"branch_id": self.staff_branch, "category": "rent", "description": "Edited", "amount": 50,
                "payment_method": "bank_transfer"}

    def test_cross_branch_expense_update_is_audited(self):
        r = self.c.put(f"/api/finance/expenses/{self.expense_id}", json=self.payload(), headers=self.staff)
        self.assertEqual(r.status_code, 404)  # existence across branches is still not leaked
        rows = denied_rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0][0], "inventory")
        self.assertIn(f"/api/finance/expenses/{self.expense_id}", rows[0][1])

    def test_cross_branch_expense_delete_is_audited(self):
        r = self.c.delete(f"/api/finance/expenses/{self.expense_id}", headers=self.staff)
        self.assertEqual(r.status_code, 404)
        rows = denied_rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0][0], "inventory")
        self.assertIn(f"/api/finance/expenses/{self.expense_id}", rows[0][1])

    def test_einvoice_run_now_owner_only_is_audited(self):
        # a pharmacist passes the router role gate; the owner-only check inside denies him
        r = self.c.post("/api/einvoice/run-now", headers=self.staff)
        self.assertEqual(r.status_code, 403)
        rows = denied_rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0][0], "inventory")
        self.assertIn("/api/einvoice/run-now", rows[0][1])

    def test_einvoice_reissue_owner_only_is_audited(self):
        r = self.c.post("/api/einvoice/queue/1/reissue", headers=self.staff)
        self.assertEqual(r.status_code, 403)
        rows = denied_rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertIn("reissue", rows[0][1])

    def test_einvoice_payload_other_branch_is_audited(self):
        r = self.c.get(f"/api/einvoice/sales/{self.sale_id}/payload", headers=self.staff)
        self.assertEqual(r.status_code, 403)
        rows = denied_rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertIn(f"/api/einvoice/sales/{self.sale_id}/payload", rows[0][1])

    def test_owner_writes_still_work(self):
        r = self.c.put(f"/api/finance/expenses/{self.expense_id}",
                       json={"branch_id": self.main_branch, "category": "rent", "description": "Main branch rent",
                             "amount": 120, "payment_method": "bank_transfer"}, headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(denied_rows(), [])


if __name__ == "__main__":
    unittest.main()
