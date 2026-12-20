"""An approved no-invoice return pays what the owner approved (#2784).

Measured on `141bddc5`: a no-invoice return above the owner's limit was quoted from the sale lines it consumes, and
re-quoted at approval from the shelf. Sell a box at 64.60, raise the shelf to 68.00, ask for three boxes back: the
request stores 193.80, the owner approves it, and the approval answers

    409 return_request_amount_changed - "approved for 193.80 EGP but is worth 204.00 EGP now, so nothing was paid"

so the cashier is sent to start again, and the fresh request fails the same way for as long as the two prices
differ - which is the ordinary case after any price change or any discount.

The quote now walks the open sale lines exactly as the execute path does for a return with no invoice behind it.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_approval_quote_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'approval_quote.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.clock import today as clock_today  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"),
          "pharmacist": ("pharmacist", "pharma123"), "assistant": ("assistant", "assist123")}


class ApprovalQuoteReadsTheSaleLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            if role == "assistant":
                cls.branch = r.json()["user"]["branch_id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def ensure_shift(self):
        cur = self.call("admin", "GET", "/api/shifts/current").json()
        if cur.get("shift") is None:
            r = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 2000})
            self.assertEqual(r.status_code, 200, r.text)

    def a_sold_medicine(self, qty=3):
        """Sell `qty` boxes through the API, then raise the shelf price: the sale line and today's shelf disagree."""
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == self.branch, MedicineBatch.status == "active",
                         MedicineBatch.quantity > qty + 10, MedicineBatch.expiry_date > clock_today(),
                         Medicine.requires_prescription == False).first())  # noqa: E712
            med_id, sold_price = b.medicine_id, float(b.medicine.selling_price)
        finally:
            db.close()
        body = {"branch_id": self.branch, "items": [{"medicine_id": med_id, "quantity": qty, "unit": "box"}],
                "payment_method": "cash", "amount_paid": 100000}
        r = self.call("assistant", "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        # the shelf moves after the sale: this is the ordinary case the approval has to survive
        r = self.call("admin", "PUT", f"/api/medicines/{med_id}",
                      {"selling_price": f"{sold_price + 3.40:.2f}", "allow_large_price_change": True})
        self.assertIn(r.status_code, (200, 201), r.text)
        return med_id

    def test_an_approved_no_invoice_return_pays_the_figure_the_owner_approved(self):
        self.ensure_shift()
        # low enough that a two-box return is above it whatever the pack costs
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": "50"}})
        self.assertEqual(200, r.status_code, r.text)
        med_id = self.a_sold_medicine()

        r = self.call("pharmacist", "POST", "/api/returns", {
            "branch_id": self.branch, "refund_method": "cash", "reason": "customer changed their mind",
            "items": [{"medicine_id": med_id, "quantity": 2, "unit": "box",
                       "batch_number": "QUOTE-2",
                       "expiry_date": (date.today() + timedelta(days=365)).isoformat(),
                       "create_missing_batch": True}]})
        self.assertEqual(200, r.status_code, r.text)
        requested = r.json()
        self.assertTrue(requested.get("pending"), requested)
        approved_value = requested["refund_amount"]

        approved = self.call("admin", "POST", f"/api/return-approval-requests/{requested['request_id']}/approve", {})
        self.assertEqual(200, approved.status_code, approved.text)
        # what left the drawer is the figure the owner signed, not today's shelf
        paid = approved.json()["sale_return"]["refund_amount"]
        self.assertEqual(float(approved_value), float(paid),
                         f"approved for {approved_value}, paid out {paid}")


if __name__ == "__main__":
    unittest.main()
