"""Owner sees who put money in and took money out of the drawer during the shift, per person and per session.
Everyone else gets no such breakdown (blind close)."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dbp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dbp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.finance.finance_service import EXPENSE_CATEGORIES  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


class ShiftSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.merge(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def login(self, u, p):
        r = self.c.post("/api/auth/login", json={"username": u, "password": p}, headers={"X-Device-Id": "pc1"})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        return {"Authorization": f"Bearer {j['access_token']}"}, j

    def test_owner_summary(self):
        hs, js = self.login("shift", "shift123")
        branch = js["user"]["branch_id"]
        sid = self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=hs).json()["id"]
        hc, jc = self.login("cashier", "cash123")
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active", MedicineBatch.quantity > 5,
                         MedicineBatch.expiry_date > clock.today(), Medicine.requires_prescription == False).first())
            mid = b.medicine_id
            db.merge(SystemSetting(key="cash_out_approval_threshold", value="5"))
            db.commit()
        finally:
            db.close()
        body = {"branch_id": branch, "items": [{"medicine_id": mid, "quantity": 1, "unit": "box"}], "payment_method": "cash", "amount_paid": 100000}
        self.assertEqual(self.c.post("/api/sales", json=body, headers=hc).status_code, 200)
        r = self.c.post(f"/api/shifts/{sid}/cash-out", json={"category": "supplies", "description": "boxes", "amount": 50}, headers=hs)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"))
        # still open: summary refused
        ha, ja = self.login("admin", "admin123")
        self.assertEqual(self.c.get(f"/api/shifts/{sid}/summary", headers=ha).status_code, 400)
        closed = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 1, "difference_reason": "blind count"}, headers=hs)
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertNotIn("by_person", closed.json()["slip"])
        self.assertNotIn("cash_out_requests", closed.json()["slip"])
        # the shift manager prints the staff copy: sales, payment split, returns, top items and the counted
        # cash, but never the owner-only money rows; the cashier is still refused
        staff = self.c.get(f"/api/shifts/{sid}/summary", headers=hs)
        self.assertEqual(staff.status_code, 200, staff.text)
        sj = staff.json()
        for key in ("expected_cash", "difference", "by_person", "opening_cash", "cash_out_requests", "cash_sales", "cash_refunds"):
            self.assertNotIn(key, sj, f"staff slip must not carry {key}")
        for key in ("sales_total", "by_method", "counted_cash", "returns_total", "top_items"):
            self.assertIn(key, sj, f"staff slip carries {key}")
        self.assertTrue(sj["top_items"], "the shift's sale shows in the top items")
        self.assertEqual(self.c.get(f"/api/shifts/{sid}/summary", headers=hc).status_code, 403)
        sm = self.c.get(f"/api/shifts/{sid}/summary", headers=ha)
        self.assertEqual(sm.status_code, 200, sm.text)
        j = sm.json()
        self.assertIn(jc["user"]["id"], [p["user_id"] for p in j["by_person"]])
        self.assertEqual([(q["status"], q["amount"]) for q in j["cash_out_requests"]], [("expired", 50)])
        self.assertIn("expected_cash", j)


if __name__ == "__main__":
    unittest.main()
