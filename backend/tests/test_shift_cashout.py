"""Shifts and cash drawer: expected cash, blind close, who may close. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cashout_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cashout.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123"), "delivery": ("delivery", "deliver123")}


class ShiftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()  # start with no shift
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        cls.branch = None
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            if role == "cashier":
                cls.branch = r.json()["user"]["branch_id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def cash_sale(self, method="cash"):
        # read the medicine straight from the database so the test does not depend on the medicines API shape
        db = SessionLocal()
        try:
            batch = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                     .filter(MedicineBatch.branch_id == self.branch, MedicineBatch.status == "active",
                             MedicineBatch.quantity > 5, MedicineBatch.expiry_date > clock.today(),
                             Medicine.requires_prescription == False).first())
            med_id = batch.medicine_id
        finally:
            db.close()
        body = {"branch_id": self.branch, "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
                "payment_method": method, "amount_paid": 100000}
        r = self.call("cashier", "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_cash_out_keeps_variance_zero(self):
        # approval flow has its own test (test_cashout_approval.py); here every cash-out is direct
        self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": "0"}})
        sid = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 1000}).json()["id"]
        # cashier / assistant cannot record drawer payments
        for role in ("cashier", "assistant", "delivery"):
            r = self.call(role, "POST", f"/api/shifts/{sid}/cash-out", {"description": "Electricity", "amount": 100})
            self.assertEqual(r.status_code, 403, role)
        bad = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out", {"description": "x", "amount": 0})
        self.assertEqual(bad.status_code, 422)
        r1 = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out",
                       {"category": "utilities", "description": "Electricity bill", "amount": 350, "reference_no": "EL-778"})
        self.assertEqual(r1.status_code, 200, r1.text)
        r2 = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out",
                       {"category": "utilities", "description": "Internet bill", "amount": 250})
        self.assertEqual(r2.status_code, 200, r2.text)
        # a mistaken entry can be cancelled by its author while the shift is open, not by someone else
        r3 = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out", {"description": "Wrong entry", "amount": 77}).json()
        self.assertEqual(self.call("pharmacist", "DELETE", f"/api/shifts/{sid}/cash-out/{r3['id']}").status_code, 403)
        self.assertEqual(self.call("shift_manager", "DELETE", f"/api/shifts/{sid}/cash-out/{r3['id']}").status_code, 200)
        adm = self.call("admin", "GET", "/api/shifts/current").json()["shift"]
        self.assertAlmostEqual(adm["figures"]["expected_cash"], 400.0, places=2)
        self.assertEqual(len(adm["cash_outs"]), 2)
        sm = self.call("shift_manager", "GET", "/api/shifts/current").json()["shift"]
        self.assertNotIn("expected_cash", sm["figures"])
        self.assertEqual(len(sm["cash_outs"]), 2)
        # blind close with the exact remaining cash: no reason needed, slip has no expected/variance for the closer
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 400})
        self.assertEqual(r.status_code, 200, r.text)
        slip = r.json()["slip"]
        self.assertEqual(slip["counted_cash"], 400)
        self.assertEqual(len(slip["cash_outs"]), 2)
        for k in ("expected_cash", "difference", "opening_cash"):
            self.assertNotIn(k, slip)
        self.assertNotIn("expected_cash", r.json())
        # closed shift: no more cash-outs
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out", {"description": "Late", "amount": 5}).status_code, 400)
        hist = [x for x in self.call("admin", "GET", "/api/shifts").json() if x["id"] == sid][0]
        self.assertEqual(hist["difference"], 0)
        self.assertEqual(len(hist["cash_outs"]), 2)

    def test_owner_slip_has_variance(self):
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete(); db.query(Shift).delete(); db.commit()
        finally:
            db.close()
        sid = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 500}).json()["id"]
        self.call("admin", "POST", f"/api/shifts/{sid}/cash-out", {"description": "Water bill", "amount": 100})
        r = self.call("admin", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 390, "difference_reason": "Short"})
        slip = r.json()["slip"]
        self.assertEqual(slip["expected_cash"], 400)
        self.assertEqual(slip["difference"], -10)


if __name__ == "__main__":
    unittest.main()
