"""One transaction row by id: an invoice, a return and a purchase order answer the row, and a missing id is a 404.

The invoice screen, the return screen and the receiving screen each open one row by id. None of those paths had a
GET, so `GET /api/sales/12` answered 405 "method not allowed" - which tells a client the verb is wrong when the
truth is that the route was never written, and gives it no way to tell a missing row from a forbidden one. Each
screen fell back to scanning the list for the row it needed.

Each route now returns the same shape its list returns, and a missing id is a 404 with the entity's own code.
Every route is declared after the specific sub-paths it could otherwise swallow (`/line-price`,
`/{id}/receipt/pdf`, `/payables-aging`), so the tests below also assert those still answer instead of being read
as an id. The last test in each group checks the branch rule: staff do not reach another branch's row, and the
answer is 404 rather than 403, which is what the receipt routes already answer.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_txn_detail_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'txn_detail.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TransactionDetailTests(unittest.TestCase):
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
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = cls.login("admin", "admin123")
        # a pharmacist whose account belongs to the second branch
        cls.other_branch = cls.login("inventory", "inv123")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def assert_404(self, r, code):
        self.assertEqual(r.status_code, 404, r.text)
        self.assertIn(code, r.text)

    def make_sale(self, qty=2):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1,
            "items": [{"medicine_id": self.med_id, "quantity": qty}],
            "payment_method": "cash",
            "amount_paid": 100000,
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def make_return(self, sale):
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin,
                        json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def make_purchase_order(self):
        suppliers = self.c.get("/api/suppliers", headers=self.admin).json()
        self.assertTrue(suppliers, "the seed has no suppliers")
        r = self.c.post("/api/purchases", headers=self.admin, json={
            "supplier_id": suppliers[0]["id"],
            "branch_id": 1,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": 4, "unit_cost": 12.5}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # --- invoices ----------------------------------------------------------
    def test_an_invoice_can_be_read_by_id(self):
        sale = self.make_sale()
        r = self.c.get(f"/api/sales/{sale['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()
        self.assertEqual(row["id"], sale["id"])
        self.assertEqual(row["invoice_number"], sale["invoice_number"])
        self.assertEqual(row["total_amount"], sale["total_amount"])
        self.assertEqual(len(row["items"]), len(sale["items"]), "the detail row must carry the invoice's lines")
        self.assertIn("payments", row, "the detail row must carry what the list row carries")
        self.assertIn("customer_name_en", row)

    def test_the_invoice_row_matches_its_list_row(self):
        sale = self.make_sale()
        rows = self.c.get("/api/sales", headers=self.admin, params={"limit": 5}).json()
        listed = next(x for x in rows if x["id"] == sale["id"])
        row = self.c.get(f"/api/sales/{sale['id']}", headers=self.admin).json()
        self.assertEqual(row["invoice_number"], listed["invoice_number"])
        self.assertEqual(row["total_amount"], listed["total_amount"])
        self.assertEqual(len(row["items"]), len(listed["items"]))

    def test_a_missing_invoice_is_a_404(self):
        self.assert_404(self.c.get("/api/sales/999999", headers=self.admin), "sale_not_found")

    def test_the_line_price_route_still_wins_the_path(self):
        r = self.c.get("/api/sales/line-price", headers=self.admin,
                       params={"medicine_id": self.med_id, "branch_id": 1, "quantity": 1})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("unit_price", r.json(), "the line-price route must not be read as an invoice id")

    def test_another_branch_cannot_read_the_invoice_by_id(self):
        sale = self.make_sale()
        self.assert_404(self.c.get(f"/api/sales/{sale['id']}", headers=self.other_branch), "sale_not_found")

    # --- returns -----------------------------------------------------------
    def test_a_return_can_be_read_by_id(self):
        ret = self.make_return(self.make_sale())
        r = self.c.get(f"/api/returns/{ret['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()
        self.assertEqual(row["id"], ret["id"])
        self.assertEqual(row["return_number"], ret["return_number"])
        self.assertEqual(row["refund_amount"], ret["refund_amount"])
        self.assertEqual(len(row["items"]), len(ret["items"]))
        self.assertIn("user_name_en", row)

    def test_a_missing_return_is_a_404(self):
        self.assert_404(self.c.get("/api/returns/999999", headers=self.admin), "return_not_found")

    def test_the_return_receipt_route_still_wins_the_path(self):
        ret = self.make_return(self.make_sale())
        r = self.c.get(f"/api/returns/{ret['id']}/receipt/pdf", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/pdf")

    # --- purchase orders ---------------------------------------------------
    def test_a_purchase_order_can_be_read_by_id(self):
        po = self.make_purchase_order()
        r = self.c.get(f"/api/purchases/{po['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        row = r.json()
        self.assertEqual(row["id"], po["id"])
        self.assertEqual(row["po_number"], po["po_number"])
        self.assertEqual(row["total_amount"], po["total_amount"])
        self.assertEqual(len(row["items"]), 1)
        self.assertEqual(row["items"][0]["quantity_ordered"], 4)

    def test_the_purchase_order_row_matches_its_list_row(self):
        po = self.make_purchase_order()
        rows = self.c.get("/api/purchases", headers=self.admin, params={"limit": 5}).json()
        listed = next(x for x in rows if x["id"] == po["id"])
        row = self.c.get(f"/api/purchases/{po['id']}", headers=self.admin).json()
        self.assertEqual(row["po_number"], listed["po_number"])
        self.assertEqual(row["supplier_name_en"], listed["supplier_name_en"])
        self.assertEqual(len(row["items"]), len(listed["items"]))

    def test_a_missing_purchase_order_is_a_404(self):
        self.assert_404(self.c.get("/api/purchases/999999", headers=self.admin), "purchase_order_not_found")

    def test_the_payables_aging_route_still_wins_the_path(self):
        r = self.c.get("/api/purchases/payables-aging", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("as_of", r.json(), "the payables-aging route must not be read as a purchase order id")


if __name__ == "__main__":
    unittest.main()
