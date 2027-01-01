"""A refunded sale says how much came back and which drawer paid it.

The row used to answer "refunded" and stop there: no amount anywhere in it, though the invoice total is what went
back, and no sign of the drawer that paid it although `sales.refund_shift_id` records exactly that. On a partial
return the row stayed "completed" with nothing to say how much of it had come back. A shift close cannot answer the
question a different-shift refund raises without both figures. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salerow_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'salerow.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
          "pharmacist": ("pharmacist", "pharma123")}


class SaleRowRefundAmount(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.is_active.is_(True)).first()
            cls.med_id = med.id
            cls.branch_id = db.query(Branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        with SessionLocal() as db:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()

    def open_shift(self, role, register_id=None):
        body = {"branch_id": self.branch_id, "opening_cash": 1000}
        if register_id:
            body["register_id"] = register_id
        r = self.c.post("/api/shifts/open", headers=self.h[role], json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def sell(self, quantity=2, discount=0):
        r = self.c.post("/api/sales", headers=self.h["cashier"], json={
            "branch_id": self.branch_id,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": "box"}],
            "payment_method": "cash", "amount_paid": 100000, "discount_amount": discount,
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def row(self, sale_id):
        r = self.c.get("/api/sales?limit=200", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rows = [s for s in r.json() if s["id"] == sale_id]
        self.assertEqual(len(rows), 1, f"sale {sale_id} is not on the sales page")
        return rows[0]

    def second_drawer(self):
        r = self.c.post("/api/registers", headers=self.h["admin"],
                        json={"branch_id": self.branch_id, "name": "Window 2"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_a_refunded_row_says_the_amount_and_the_drawer_that_paid_it(self):
        sale_shift = self.open_shift("cashier")
        sale = self.sell(quantity=2, discount=4.6)
        refund_shift = self.open_shift("pharmacist", self.second_drawer())
        self.assertNotEqual(sale_shift, refund_shift)
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 200, r.text)
        row = self.row(sale["id"])
        self.assertEqual(row["status"], "refunded")
        self.assertAlmostEqual(float(row["refunded_total"]), float(sale["total_amount"]), places=2)
        self.assertEqual(row["refund_shift_id"], refund_shift,
                         "the drawer that paid the refund, not the drawer that took the sale")
        self.assertNotEqual(row["refund_shift_id"], sale_shift)

    def test_a_partial_return_shows_its_amount_on_the_sale_and_on_the_line(self):
        self.open_shift("cashier")
        sale = self.sell(quantity=2)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h["cashier"], json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "one box back"})
        self.assertEqual(r.status_code, 200, r.text)
        returned = float(r.json()["refund_amount"])
        self.assertGreater(returned, 0)
        row = self.row(sale["id"])
        self.assertEqual(row["status"], "completed")  # part of the invoice is still the customer's
        self.assertAlmostEqual(float(row["refunded_total"]), returned, places=2)
        self.assertEqual(len(row["returns"]), 1)
        self.assertEqual(row["returns"][0]["refund_amount"], row["refunded_total"])
        self.assertAlmostEqual(float(row["items"][0]["returned_amount"]), returned, places=2)
        self.assertEqual(row["items"][0]["returned_quantity"], 1.0)


if __name__ == "__main__":
    unittest.main()
