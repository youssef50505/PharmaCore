"""After a handover, movements tagged with the shift before the handover must not count again (area 5 report)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_handoverdc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Medicine, MedicineBatch, Shift, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123")}


class HandoverDoubleCountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftHandover).delete(); db.query(ShiftMember).delete(); db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.ids = {}, {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.ids[role] = r.json()["user"]["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def figures(self):
        return self.call("admin", "GET", "/api/shifts/current").json()["shift"]

    def test_cash_out_before_handover_counts_once(self):
        sid = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 750}).json()["id"]
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out",
                      {"category": "other", "amount": 50, "description": "cleaning supplies", "reference_no": "RC-1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.figures()["figures"]["expected_cash"], 700.0, places=2)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover",
                      {"to_user_id": self.ids["pharmacist"], "counted_cash": 700})
        self.assertEqual(r.status_code, 200, r.text)
        after = self.figures()
        self.assertAlmostEqual(after["figures"]["expected_cash"], 700.0, places=2)  # was 650: the cash-out counted twice
        self.assertAlmostEqual(after["figures"]["cash_expenses"], 0.0, places=2)
        # the per-person table must not charge the previous holder again either
        summary = self.call("admin", "GET", f"/api/shifts/{sid}/summary")
        if summary.status_code == 200:
            for row in summary.json().get("by_person", []):
                self.assertNotEqual(row["net"], -50.0, f"{row['name']} charged the pre-handover cash-out again")
        self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 700})

    def test_cash_sale_and_cash_out_before_handover_count_once(self):
        db = SessionLocal()
        try:
            med = db.query(Medicine).order_by(Medicine.id).first()
        finally:
            db.close()
        sid = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 750}).json()["id"]
        r = self.call("shift_manager", "POST", "/api/sales",
                      {"branch_id": 1, "items": [{"medicine_id": med.id, "quantity": 1}], "payment_method": "cash",
                       "amount_paid": 1000, "tax_rate": 0})
        self.assertEqual(r.status_code, 200, r.text)
        sale_total = r.json()["total_amount"]
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out",
                      {"category": "transport", "amount": 50, "description": "courier", "reference_no": "RC-2"})
        self.assertEqual(r.status_code, 200, r.text)
        expected_now = 750 + sale_total - 50
        self.assertAlmostEqual(self.figures()["figures"]["expected_cash"], expected_now, places=2)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover",
                      {"to_user_id": self.ids["pharmacist"], "counted_cash": expected_now})
        self.assertEqual(r.status_code, 200, r.text)
        after = self.figures()
        self.assertAlmostEqual(after["figures"]["expected_cash"], expected_now, places=2)
        self.assertAlmostEqual(after["figures"]["cash_sales"], 0.0, places=2)  # the sale must not count again either


if __name__ == "__main__":
    unittest.main()
