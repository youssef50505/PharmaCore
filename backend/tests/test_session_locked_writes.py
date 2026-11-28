"""A locked or closed work session can not write anything (sale, expense, shift). Unlocking gives a new session and the
next sale is stamped with it. Nothing is stored for the refused calls."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lockw_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lockw.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Expense, Medicine, MedicineBatch, Sale, SystemSetting, User  # noqa: E402
from app.modules.finance.finance_service import EXPENSE_CATEGORIES  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


class LockedWriteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.merge(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _login(self, user, pw):
        r = self.c.post("/api/auth/login", json={"username": user, "password": pw}, headers={"X-Device-Id": "pc1"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _sale_body(self, branch):
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active", MedicineBatch.quantity > 5,
                         MedicineBatch.expiry_date > clock.today(), Medicine.requires_prescription == False).first())
            mid = b.medicine_id
        finally:
            db.close()
        return {"branch_id": branch, "items": [{"medicine_id": mid, "quantity": 1, "unit": "box"}], "payment_method": "cash", "amount_paid": 100000}

    def test_locked_session_cannot_write_then_unlock_stamps_new_session(self):
        db = SessionLocal()
        try:
            branch = db.query(User).filter(User.username == "cashier").first().branch_id
        finally:
            db.close()
        admin = self._login("admin", "admin123")
        opened = self.c.post(
            "/api/shifts/open",
            json={"branch_id": branch, "opening_cash": 0},
            headers={"Authorization": f"Bearer {admin['access_token']}"},
        )
        self.assertEqual(opened.status_code, 200, opened.text)

        info = self._login("cashier", "cash123")
        tok, sid, branch = info["access_token"], info["session"]["id"], info["user"]["branch_id"]
        h = {"Authorization": f"Bearer {tok}"}
        ok = self.c.post("/api/sales", json=self._sale_body(branch), headers=h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["session_id"], sid)

        self.assertEqual(self.c.post("/api/sessions/lock", json={}, headers=h).status_code, 200)
        db = SessionLocal()
        sales_before, exp_before = db.query(Sale).count(), db.query(Expense).count()
        db.close()
        r = self.c.post("/api/sales", json=self._sale_body(branch), headers=h)
        self.assertEqual((r.status_code, r.json()["detail"]), (401, "session_locked"))
        admin_info = self._login("admin", "admin123")
        r = self.c.post("/api/finance/expenses", json={"branch_id": branch, "category": sorted(EXPENSE_CATEGORIES)[0], "description": "x", "amount": 1},
                        headers={"Authorization": "Bearer " + tok})
        self.assertEqual(r.status_code, 401)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Sale).count(), sales_before)
            self.assertEqual(db.query(Expense).count(), exp_before)
        finally:
            db.close()

        # someone else can not unlock it, the same person can, and the new sale carries the new session
        bad = self.c.post("/api/sessions/unlock", json={"username": "pharmacist", "password": "pharma123"}, headers=h)
        self.assertEqual(bad.status_code, 403)
        un = self.c.post("/api/sessions/unlock", json={"password": "cash123"}, headers={**h, "X-Device-Id": "pc1"})
        self.assertEqual(un.status_code, 200, un.text)
        new_sid = un.json()["session"]["id"]
        self.assertNotEqual(new_sid, sid)
        ok2 = self.c.post("/api/sales", json=self._sale_body(branch), headers={"Authorization": f"Bearer {un.json()['access_token']}"})
        self.assertEqual(ok2.status_code, 200, ok2.text)
        self.assertEqual(ok2.json()["session_id"], new_sid)
        self.assertTrue(admin_info["access_token"])

    def test_logged_out_token_cannot_write(self):
        info = self._login("pharmacist", "pharma123")
        h = {"Authorization": f"Bearer {info['access_token']}"}
        self.assertEqual(self.c.post("/api/auth/logout", headers=h).status_code, 200)
        r = self.c.post("/api/sales", json=self._sale_body(info["user"]["branch_id"]), headers=h)
        self.assertEqual((r.status_code, r.json()["detail"]), (401, "session_closed"))
        db = SessionLocal()
        try:
            self.assertTrue(db.query(AuditLog).filter(AuditLog.action == "SESSION_CLOSED", AuditLog.session_id == info["session"]["id"]).count() >= 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
