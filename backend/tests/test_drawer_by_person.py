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

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.routers.admin import EXPENSE_CATEGORIES  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app import clock


class DrawerByPersonTests(unittest.TestCase):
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

    def test_breakdown_owner_only(self):
        hs, js = self.login("shift", "shift123")
        branch = js["user"]["branch_id"]
        self.assertEqual(self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=hs).status_code, 200)
        hc, jc = self.login("cashier", "cash123")
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active", MedicineBatch.quantity > 5,
                         MedicineBatch.expiry_date > clock.today(), Medicine.requires_prescription == False).first())
            mid = b.medicine_id
        finally:
            db.close()
        body = {"branch_id": branch, "items": [{"medicine_id": mid, "quantity": 1, "unit": "box"}], "payment_method": "cash", "amount_paid": 100000}
        s1 = self.c.post("/api/sales", json=body, headers=hc).json()
        s2 = self.c.post("/api/sales", json=body, headers=hc).json()
        hp, jp = self.login("pharmacist", "pharma123")
        self.assertEqual(self.c.post(f"/api/sales/{s2['id']}/refund", headers=hp).status_code, 200)
        ha, ja = self.login("admin", "admin123")
        r = self.c.post("/api/finance/expenses", json={"branch_id": branch, "category": sorted(EXPENSE_CATEGORIES)[0], "description": "tape", "amount": 10, "payment_method": "cash"}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)

        cur = self.c.get("/api/shifts/current", headers=ha).json()["shift"]
        rows = {p["user_id"]: p for p in cur["by_person"]}
        c = rows[jc["user"]["id"]]
        self.assertAlmostEqual(c["cash_sales"], s1["total_amount"] + s2["total_amount"], places=2)
        self.assertEqual(c["session_ids"], [jc["session"]["id"]])
        p = rows[jp["user"]["id"]]
        self.assertAlmostEqual(p["cash_refunds"], s2["total_amount"], places=2)
        a = rows[ja["user"]["id"]]
        self.assertAlmostEqual(a["cash_expenses"], 10, places=2)
        self.assertAlmostEqual(sum(x["net"] for x in cur["by_person"]), cur["figures"]["expected_cash"] - 100, places=2)
        for h in (hs, hc, hp):
            sh = self.c.get("/api/shifts/current", headers=h).json()["shift"]
            self.assertNotIn("by_person", sh)
            self.assertNotIn("by_person", sh.get("figures", {}))


if __name__ == "__main__":
    unittest.main()
