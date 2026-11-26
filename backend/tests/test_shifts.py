"""Shifts and cash drawer: expected cash, blind close, who may close. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shift_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'shift.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.seed import seed_database  # noqa: E402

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
                             MedicineBatch.quantity > 5, MedicineBatch.expiry_date > date.today(),
                             Medicine.requires_prescription == False).first())
            med_id = batch.medicine_id
        finally:
            db.close()
        body = {"branch_id": self.branch, "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
                "payment_method": method, "amount_paid": 100000}
        r = self.call("cashier", "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_full_drawer_flow(self):
        # nobody can open except the people who may close
        for role in ("cashier", "assistant", "delivery"):
            self.assertEqual(self.call(role, "POST", "/api/shifts/open", {"opening_cash": 100}).status_code, 403, role)
        r = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        self.assertEqual(self.call("pharmacist", "POST", "/api/shifts/open", {"opening_cash": 1}).status_code, 400)

        sale = self.cash_sale("cash")
        self.cash_sale("card")  # card money is not in the drawer
        total = sale["total_amount"]

        # owner sees the expected cash before closing
        adm = self.call("admin", "GET", "/api/shifts/current").json()["shift"]
        self.assertAlmostEqual(adm["figures"]["expected_cash"], 500 + total, places=2)
        self.assertEqual(adm["figures"]["invoices"], 2)
        # shift manager sees his shift results but not the drawer amount
        sm = self.call("shift_manager", "GET", "/api/shifts/current").json()["shift"]
        self.assertEqual(sm["figures"]["invoices"], 2)
        self.assertNotIn("expected_cash", sm["figures"])
        self.assertNotIn("expected_cash", sm)
        # cashier only sees that a shift is open
        cs = self.call("cashier", "GET", "/api/shifts/current").json()["shift"]
        self.assertNotIn("figures", cs)
        self.assertFalse(cs["can_close"])

        # refund of the cash sale takes the money out of the drawer; a cash expense too
        self.assertEqual(self.call("pharmacist", "POST", f"/api/sales/{sale['id']}/refund").status_code, 200)
        exp = {"branch_id": self.branch, "category": "other", "description": "Cleaning", "amount": 100, "payment_method": "cash"}
        self.assertEqual(self.call("admin", "POST", "/api/finance/expenses", exp).status_code, 200)
        adm = self.call("admin", "GET", "/api/shifts/current").json()["shift"]
        self.assertAlmostEqual(adm["figures"]["expected_cash"], 400.0, places=2)

        # assistant, cashier, delivery cannot close
        for role in ("assistant", "cashier", "delivery"):
            self.assertEqual(self.call(role, "POST", f"/api/shifts/{sid}/close", {"counted_cash": 400}).status_code, 403, role)
        # shift manager counts blind: 395 in the drawer
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 395, "notes": "5 short", "difference_reason": "Change given wrong"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("expected_cash", r.json())
        self.assertNotIn("difference", r.json())
        # cannot close twice
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 400}).status_code, 400)
        # owner sees expected, counted and the difference afterwards
        hist = self.call("admin", "GET", "/api/shifts").json()
        row = next(s for s in hist if s["id"] == sid)
        self.assertAlmostEqual(row["expected_cash"], 400.0, places=2)
        self.assertAlmostEqual(row["counted_cash"], 395.0, places=2)
        self.assertAlmostEqual(row["difference"], -5.0, places=2)
        sm_hist = self.call("shift_manager", "GET", "/api/shifts").json()
        self.assertTrue(all("difference" not in s for s in sm_hist))
        # a new shift can be opened after closing
        self.assertEqual(self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 0}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
