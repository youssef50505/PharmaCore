"""A cart parked at the till and resumed after the drawer was closed settles into the drawer that sells it.

A hold is only a saved cart: it never touches the drawer or the books. So the money must land where the sale is
actually made - in the shift open when the customer comes back - and the drawer that was counted and closed
before that must not move a piaster afterwards. This walks it: park a cart in shift A, count and close A, open
shift B, resume the cart, sell it, and then read both drawers and the day sheet. Isolated temporary SQLite
database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_heldclose_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'heldclose.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class HeldAcrossShiftCloseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            med.strips_per_box, med.tablets_per_strip = 2, 5
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]

    def _open(self, opening: float) -> int:
        r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": opening})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()["id"]

    def _cart(self) -> dict:
        return {"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "tablet"}]}

    def test_a_cart_resumed_after_the_drawer_closed_settles_into_the_new_drawer(self):
        shift_a = self._open(1000)

        parked = self.c.post("/api/held-invoices", headers=self.h, json=self._cart())
        self.assertEqual(200, parked.status_code, parked.text)
        held_id = parked.json()["id"]

        closed_a = self.c.post(f"/api/shifts/{shift_a}/close", headers=self.h,
                               json={"counted_cash": 1000, "difference_reason": "", "notes": ""})
        self.assertEqual(200, closed_a.status_code, closed_a.text)

        shift_b = self._open(500)

        listed = self.c.get("/api/held-invoices?branch_id=1", headers=self.h)
        self.assertEqual(200, listed.status_code, listed.text)
        self.assertIn(held_id, [row["id"] for row in listed.json()["held_invoices"]],
                      "the parked cart is still at the till after the drawer changed")

        resumed = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.h)
        self.assertEqual(200, resumed.status_code, resumed.text)

        sale = self.c.post("/api/sales", headers=self.h, json=self._cart())
        self.assertEqual(200, sale.status_code, sale.text)
        body = sale.json()
        total = body["total_amount"]
        self.assertAlmostEqual(total, 13.60, places=2, msg="two tablets at 6.80")
        from app.models import Sale
        db = SessionLocal()
        try:
            stored = db.get(Sale, body["id"])
            sold_in = stored.shift_id
        finally:
            db.close()
        self.assertEqual(shift_b, sold_in, "the sale belongs to the drawer that sold it")

        # the drawer that was counted before the customer came back does not move
        day = self.c.get("/api/finance/daily-closing?branch_id=1", headers=self.h).json()
        rows = {row["id"]: row for row in day["shifts"]}
        self.assertAlmostEqual(rows[shift_a]["expected_cash"], 1000.00, places=2,
                               msg="the closed drawer still expects exactly what it was counted at")
        self.assertAlmostEqual(rows[shift_a]["counted_cash"], 1000.00, places=2)
        self.assertAlmostEqual(rows[shift_b]["expected_cash"], 500.00 + total, places=2,
                               msg="the new drawer holds its float plus the sale")
        # the day settles only counted drawers: A is settled at 1000.00, B is still open with its float and the sale
        self.assertAlmostEqual(day["reconciliation"]["expected_cash"], 1000.00, places=2)
        self.assertEqual(1, day["reconciliation"]["open_shifts"])

        closed_b = self.c.post(f"/api/shifts/{shift_b}/close", headers=self.h,
                               json={"counted_cash": 500.00 + total, "difference_reason": "", "notes": ""})
        self.assertEqual(200, closed_b.status_code, closed_b.text)
        day = self.c.get("/api/finance/daily-closing?branch_id=1", headers=self.h).json()
        self.assertAlmostEqual(day["reconciliation"]["expected_cash"], 1000.00 + 500.00 + total, places=2,
                               msg="both drawers counted: the day expects both floats and the sale, once")


if __name__ == "__main__":
    unittest.main()
