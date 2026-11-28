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

    def test_by_person_matches_figures_with_cash_returns_and_other_branch_payments(self):
        """Review: the per-person net must add up to the drawer figures (cash returns count, another branch's supplier cash does not)."""
        from datetime import timedelta
        from app.models import Branch, Supplier, SupplierPayment, SaleReturn
        ha, ja = self.login("admin", "admin123")
        hs, js = self.login("shift", "shift123")
        branch = js["user"]["branch_id"]
        if not self.c.get("/api/shifts/current", headers=hs).json()["shift"]:
            self.assertEqual(self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=hs).status_code, 200)
        with SessionLocal() as db:
            other = db.query(Branch).filter(Branch.id != branch).first().id
            sup = db.query(Supplier).first().id
            db.add(SaleReturn(branch_id=branch, user_id=ja["user"]["id"], refund_method="cash", refund_amount=7.0, created_at=clock.now()))
            db.add(SupplierPayment(supplier_id=sup, amount=50.0, payment_method="cash", paid_by=ja["user"]["id"], branch_id=other, paid_at=clock.now()))
            db.commit()
        cur = self.c.get("/api/shifts/current", headers=ha).json()["shift"]
        opening = cur["opening_cash"]
        self.assertAlmostEqual(sum(x["net"] for x in cur["by_person"]), cur["figures"]["expected_cash"] - opening, places=2)

    def test_void_only_removes_cash_drawer_payments(self):
        """Review: the shift void endpoint must not delete a bank or card expense that happens to fall in the shift window."""
        ha, ja = self.login("admin", "admin123")
        hs, js = self.login("shift", "shift123")
        branch = js["user"]["branch_id"]
        cur = self.c.get("/api/shifts/current", headers=hs).json()["shift"]
        if not cur:
            self.assertEqual(self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=hs).status_code, 200)
            cur = self.c.get("/api/shifts/current", headers=hs).json()["shift"]
        r = self.c.post("/api/finance/expenses", json={"branch_id": branch, "category": "rent", "description": "bank rent", "amount": 30, "payment_method": "bank_transfer"}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.delete(f"/api/shifts/{cur['id']}/cash-out/{r.json()['id']}", headers=ha)
        self.assertEqual(r.status_code, 400, r.text)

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
