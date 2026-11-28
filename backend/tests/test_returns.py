"""Partial returns: stock, money, shift figures, roles. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest

from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_returns_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'returns.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core.clock import now as clock_now, today as clock_today  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "delivery": ("delivery", "deliver123")}


class ReturnTests(unittest.TestCase):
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
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            if role == "assistant":
                cls.branch = r.json()["user"]["branch_id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def batch_qty(self, batch_id):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first().quantity
        finally:
            db.close()

    def make_sale(self, qty=3):
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == self.branch, MedicineBatch.status == "active",
                         MedicineBatch.quantity > 10, MedicineBatch.expiry_date > clock_today(),
                         Medicine.requires_prescription == False).first())
            med_id = b.medicine_id
        finally:
            db.close()
        body = {"branch_id": self.branch, "items": [{"medicine_id": med_id, "quantity": qty, "unit": "box"}],
                "payment_method": "cash", "amount_paid": 100000}
        r = self.call("assistant", "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_partial_returns_flow(self):
        r = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 200})
        self.assertEqual(r.status_code, 200, r.text)
        sale = self.make_sale(3)
        item = sale["items"][0]
        batch_before = None
        db = SessionLocal()
        try:
            from app.models import SaleItem
            bid = db.query(SaleItem).filter(SaleItem.id == item["id"]).first().batch_id
        finally:
            db.close()
        batch_before = self.batch_qty(bid)

        # delivery cannot return, everybody else can
        body = {"items": [{"sale_item_id": item["id"], "quantity": 1}], "reason": "wrong box"}
        self.assertEqual(self.call("delivery", "POST", f"/api/sales/{sale['id']}/returns", body).status_code, 403)

        r = self.call("assistant", "POST", f"/api/sales/{sale['id']}/returns", body)
        self.assertEqual(r.status_code, 200, r.text)
        one = r.json()
        self.assertAlmostEqual(one["refund_amount"], item["line_total"] / 3, places=1)
        self.assertEqual(self.batch_qty(bid), batch_before + 1)  # stock is back

        # the invoice stays open and shows what was returned
        shown = [s for s in self.call("admin", "GET", "/api/sales").json() if s["id"] == sale["id"]][0]
        self.assertEqual(shown["status"], "completed")
        self.assertEqual(shown["items"][0]["returned_quantity"], 1)

        # more than what is left is refused, and so is a full refund after a return
        too_many = {"items": [{"sale_item_id": item["id"], "quantity": 3}]}
        self.assertEqual(self.call("pharmacist", "POST", f"/api/sales/{sale['id']}/returns", too_many).status_code, 400)
        self.assertEqual(self.call("admin", "POST", f"/api/sales/{sale['id']}/refund").status_code, 400)

        # drawer: opening + sale - returned cash
        adm = self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]
        self.assertAlmostEqual(adm["cash_refunds"], one["refund_amount"], places=2)
        self.assertAlmostEqual(adm["expected_cash"], 200 + sale["total_amount"] - one["refund_amount"], places=2)
        self.assertAlmostEqual(adm["sales_total"], sale["total_amount"] - one["refund_amount"], places=2)

        # give back the rest: the invoice becomes refunded and the total refunded equals the invoice total
        rest = {"items": [{"sale_item_id": item["id"], "quantity": 2}]}
        r = self.call("shift_manager", "POST", f"/api/sales/{sale['id']}/returns", rest)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(one["refund_amount"] + r.json()["refund_amount"], sale["total_amount"], places=2)
        self.assertEqual(self.batch_qty(bid), batch_before + 3)
        shown = [s for s in self.call("admin", "GET", "/api/sales").json() if s["id"] == sale["id"]][0]
        self.assertEqual(shown["status"], "refunded")
        adm = self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]
        self.assertAlmostEqual(adm["expected_cash"], 200.0, places=2)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/sales/{sale['id']}/returns", rest).status_code, 400)

        # the list of returns
        rows = self.call("admin", "GET", f"/api/returns?sale_id={sale['id']}").json()
        self.assertEqual(len(rows), 2)
        self.assertEqual(self.call("delivery", "GET", "/api/returns").status_code, 403)

    def test_fully_refunded_sale_does_not_create_invoice_less_return_capacity(self):
        # A fully refunded invoice has already restored its stock; it must not authorize
        # a second, invoice-less refund for the same units.
        db = SessionLocal()
        try:
            med = Medicine(
                name_en="Fully Refunded Return Guard", name_ar="حماية المرتجع المسترد بالكامل",
                barcode="RET-FULL-REFUND-001", purchase_price=10.0, selling_price=20.0,
                min_stock=0, requires_prescription=False, strips_per_box=1, tablets_per_strip=10,
            )
            db.add(med)
            db.flush()
            batch = MedicineBatch(
                medicine_id=med.id, branch_id=self.branch, batch_number="RET-FULL-REFUND-BATCH",
                expiry_date=clock_today() + timedelta(days=300), quantity=10, initial_quantity=10,
                loose_units=0, purchase_price=10.0, status="active",
            )
            db.add(batch)
            db.commit()
            medicine_id, batch_id = med.id, batch.id
        finally:
            db.close()

        sale = self.call("assistant", "POST", "/api/sales", {
            "branch_id": self.branch,
            "items": [{"medicine_id": medicine_id, "quantity": 1, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        })
        self.assertEqual(sale.status_code, 200, sale.text)
        refunded = self.call("admin", "POST", f"/api/sales/{sale.json()['id']}/refund")
        self.assertEqual(refunded.status_code, 200, refunded.text)

        duplicate = self.call("assistant", "POST", "/api/returns", {
            "items": [{"medicine_id": medicine_id, "quantity": 1, "batch_id": batch_id}],
            "refund_method": "cash",
        })
        self.assertEqual(duplicate.status_code, 400, duplicate.text)
        self.assertEqual(self.batch_qty(batch_id), 10)

    def test_return_invoice_without_old_sale(self):
        # An open shift so the drawer is counted.
        if self.call("admin", "GET", "/api/shifts/current").json().get("shift") is None:
            self.assertEqual(self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 100}).status_code, 200)

        # Isolate this test from seed sales: this medicine has exactly one eligible batch.
        db = SessionLocal()
        try:
            med = Medicine(
                name_en="No Invoice Return Test", name_ar="اختبار مرتجع بدون فاتورة",
                barcode="RET-NOINVOICE-001", purchase_price=10.0, selling_price=20.0,
                min_stock=0, requires_prescription=False, strips_per_box=1, tablets_per_strip=10,
            )
            db.add(med)
            db.flush()
            batch = MedicineBatch(
                medicine_id=med.id, branch_id=self.branch, batch_number="RET-CAP-001",
                expiry_date=clock_today() + timedelta(days=300), quantity=50, initial_quantity=50,
                loose_units=0, purchase_price=10.0, status="active",
            )
            db.add(batch)
            db.commit()
            med_id, batch_id, initial_qty = med.id, batch.id, batch.quantity
            price = med.selling_price
        finally:
            db.close()

        sale_body = {
            "branch_id": self.branch,
            "items": [{"medicine_id": med_id, "quantity": 2, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        }
        sale = self.call("assistant", "POST", "/api/sales", sale_body)
        self.assertEqual(sale.status_code, 200, sale.text)
        self.assertEqual(self.batch_qty(batch_id), initial_qty - 2)

        before = self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]["expected_cash"]
        body = {
            "items": [{"medicine_id": med_id, "quantity": 2, "batch_id": batch_id}],
            "refund_method": "cash",
            "reason": "customer came back",
        }
        too_many = {
            "items": [{"medicine_id": med_id, "quantity": 3, "batch_id": batch_id}],
            "refund_method": "cash",
        }
        self.assertEqual(self.call("assistant", "POST", "/api/returns", too_many).status_code, 400)
        self.assertEqual(self.batch_qty(batch_id), initial_qty - 2)

        r = self.call("assistant", "POST", "/api/returns", body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["refund_amount"], round(price * 2, 2), places=2)
        self.assertIsNone(r.json()["sale_id"])
        self.assertEqual(self.batch_qty(batch_id), initial_qty)
        after = self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]["expected_cash"]
        self.assertAlmostEqual(after, before - round(price * 2, 2), places=2)

        # The same sold quantity cannot be refunded again through another invoice-less request.
        repeated = self.call("assistant", "POST", "/api/returns", {
            "items": [{"medicine_id": med_id, "quantity": 1, "batch_id": batch_id}],
            "refund_method": "cash",
        })
        self.assertEqual(repeated.status_code, 400)

        # A later sale adds one unit of return capacity; assistant still cannot alter the price.
        one_more_sale = self.call("assistant", "POST", "/api/sales", {
            "branch_id": self.branch,
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        })
        self.assertEqual(one_more_sale.status_code, 200, one_more_sale.text)
        cheap = {"items": [{"medicine_id": med_id, "quantity": 1, "batch_id": batch_id, "unit_price": 0.5}]}
        self.assertEqual(self.call("assistant", "POST", "/api/returns", cheap).status_code, 403)
        r = self.call("pharmacist", "POST", "/api/returns", cheap)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["refund_amount"], 0.5, places=2)

        # Expired stock is rejected before any quantity is accepted.
        old = {"items": [{"medicine_id": med_id, "quantity": 1, "batch_number": "OLD1", "expiry_date": "2020-01-01"}]}
        self.assertEqual(self.call("admin", "POST", "/api/returns", old).status_code, 400)

        # One more genuine sale permits a return into a newly identified, unexpired batch.
        last_sale = self.call("assistant", "POST", "/api/sales", {
            "branch_id": self.branch,
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        })
        self.assertEqual(last_sale.status_code, 200, last_sale.text)
        new = {
            "items": [{"medicine_id": med_id, "quantity": 1, "batch_number": "RET-NEW", "expiry_date": "2030-01-01"}],
            "refund_method": "card",
        }
        self.assertEqual(self.call("shift_manager", "POST", "/api/returns", new).status_code, 200)
        bad = {"items": [{"medicine_id": med_id, "quantity": 1}], "refund_method": "gold"}
        self.assertEqual(self.call("admin", "POST", "/api/returns", bad).status_code, 400)



if __name__ == "__main__":
    unittest.main()
