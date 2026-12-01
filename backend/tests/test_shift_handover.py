"""Shifts and cash drawer: expected cash, blind close, who may close. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_handover_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'handover.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, MedicineBatch, Shift, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123"), "delivery": ("delivery", "deliver123")}


class HandoverTests(unittest.TestCase):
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
        cls.ids = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.ids[role] = r.json()["user"]["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def test_handover_flow(self):
        db = SessionLocal()
        try:
            db.query(ShiftHandover).delete(); db.query(ShiftMember).delete(); db.query(Shift).delete(); db.commit()
        finally:
            db.close()
        sid = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 500}).json()["id"]
        # only the responsible person can hand over
        self.assertEqual(self.call("cashier", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["pharmacist"], "counted_cash": 500}).status_code, 403)
        # any working role can hold the drawer now (owner's rule); handing to the current responsible still fails
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["cashier"], "counted_cash": 500}).status_code, 200)
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["pharmacist"], "counted_cash": 500}).status_code, 403)  # no longer responsible
        self.assertEqual(self.call("cashier", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["shift_manager"], "counted_cash": 500}).status_code, 200)  # hand back
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["shift_manager"], "counted_cash": 500}).status_code, 400)
        # 495 counted vs 500 expected: reason needed, and the message does not reveal the figure
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["pharmacist"], "counted_cash": 495})
        self.assertEqual(r.status_code, 409)
        self.assertNotIn("500", r.json()["detail"])  # the detail only: the random request_id can contain "500"
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["pharmacist"], "counted_cash": 495, "difference_reason": "Coins"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("expected_cash", r.text)
        self.assertNotIn("difference", r.text)
        # the old responsible person can no longer hand over; the new one can
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["pharmacist"], "counted_cash": 495}).status_code, 403)
        # owner sees the numbers, and the next expected cash starts from what was counted (495)
        adm = self.call("admin", "GET", "/api/shifts/current").json()["shift"]
        self.assertEqual(len(adm["handovers"]), 3)
        self.assertEqual(adm["handovers"][-1]["expected_cash"], 500)
        self.assertEqual(adm["handovers"][-1]["difference"], -5)
        self.assertAlmostEqual(adm["figures"]["expected_cash"], 495, places=2)
        self.assertEqual(adm["responsible"]["en"], self.call("pharmacist", "GET", "/api/shifts/current").json()["shift"]["responsible"]["en"])
        # others see who took over, never the amounts
        sm = self.call("shift_manager", "GET", "/api/shifts/current").json()["shift"]
        self.assertEqual(len(sm["handovers"]), 3)
        self.assertNotIn("counted_cash", sm["handovers"][-1])
        # the new person closes blind, counting 495: no difference for him
        r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 495})
        self.assertEqual(r.status_code, 200, r.text)
        owner_view = self.call("admin", "GET", "/api/shifts").json()[0]
        self.assertEqual(owner_view["difference"], 0)
        # a closed shift cannot be handed over
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.ids["pharmacist"], "counted_cash": 0}).status_code, 400)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "SHIFT_HANDOVER").count(), 3)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
