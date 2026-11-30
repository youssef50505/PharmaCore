"""Drawer edge cases found by an adversarial pass: amounts that round to zero, threshold on the rounded
amount, and refunds across branches. Isolated DB."""
import os
import sys
import tempfile
import unittest

from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drawer_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Sale, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core.clock import now as clock_now, today as clock_today  # noqa: E402
from support import login_headers  # noqa: E402


class DrawerEdgeCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.main = db.query(Branch).filter(Branch.is_main == True).first().id
            cls.other = db.query(Branch).filter(Branch.is_main == False).order_by(Branch.id).first().id
            admin = db.query(User).filter(User.username == "admin").first()
            for i, (branch, status) in enumerate(((cls.main, "completed"), (cls.other, "completed"))):
                db.add(Sale(invoice_number=f"INV-EDGE-{i}", branch_id=branch, cashier_id=admin.id, subtotal=100, total_amount=100,
                            amount_paid=100, payment_method="cash", status=status, created_at=clock_now()))
            db.commit()
            cls.sale_main = db.query(Sale).filter(Sale.invoice_number == "INV-EDGE-0").first().id
            cls.sale_other = db.query(Sale).filter(Sale.invoice_number == "INV-EDGE-1").first().id
            # the pharmacist works in the other branch for the refund test
            db.query(User).filter(User.username == "pharmacist").first().branch_id = cls.other
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "shift": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123")})
        cls.c.put("/api/settings", json={"settings": {"cash_out_approval_threshold": "200"}}, headers=cls.h["admin"])
        cls.sid = cls.c.post("/api/shifts/open", json={"opening_cash": 1000}, headers=cls.h["shift"]).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def cash_out(self, amount, desc):
        return self.c.post(f"/api/shifts/{self.sid}/cash-out", headers=self.h["shift"],
                           json={"category": "supplies", "description": desc, "amount": amount})

    def test_cash_out_that_rounds_to_zero_is_rejected(self):
        r = self.cash_out(0.004, "Tiny amount")
        self.assertIn(r.status_code, (400, 422), r.text)

    def test_threshold_uses_the_rounded_amount(self):
        # 200.004 is stored as 200.00, which is not above the 200 limit: recorded straight away
        ok = self.cash_out(200.004, "At the limit after rounding")
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertFalse(ok.json().get("pending"))
        # 200.006 is stored as 200.01, above the limit: waits for the owner
        big = self.cash_out(200.006, "Just above the limit")
        self.assertTrue(big.json().get("pending"), big.text)
        self.assertEqual(big.json()["amount"], 200.01)

    def test_staff_cannot_refund_a_sale_of_another_branch(self):
        r = self.c.post(f"/api/sales/{self.sale_main}/refund", headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 404, r.text)
        st = [s for s in self.c.get("/api/sales", headers=self.h["admin"]).json() if s["id"] == self.sale_main][0]["status"]
        self.assertEqual(st, "completed")

    def test_staff_can_refund_a_sale_of_own_branch(self):
        cur = self.c.get("/api/shifts/current", headers=self.h["pharmacist"]).json()
        if cur.get("shift") is None:  # a refund pays money out of the drawer, so a shift must be open
            self.assertEqual(self.c.post("/api/shifts/open", headers=self.h["pharmacist"], json={"opening_cash": 0}).status_code, 200)
        r = self.c.post(f"/api/sales/{self.sale_other}/refund", headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
