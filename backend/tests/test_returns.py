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

    def test_return_after_full_refund_blocked_no_invoice(self):
        # An invoice refunded in full already brought its goods and money back: the same items cannot come
        # back once more through the no-invoice flow (that would pay for them twice and restock them twice).
        if self.call("admin", "GET", "/api/shifts/current").json().get("shift") is None:
            self.assertEqual(self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 100}).status_code, 200)
        db = SessionLocal()
        try:
            med = Medicine(name_en="Refunded Then Returned", name_ar="اختبار مرتجع بعد استرداد",
                           barcode="PHC-RET-REFUNDED-01", purchase_price=10.0, selling_price=50.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=self.branch, batch_number="RET-REFUNDED-01",
                                 expiry_date=clock_today() + timedelta(days=30), quantity=10, loose_units=0,
                                 initial_quantity=10, purchase_price=10.0, status="active"))
            db.commit()
            med_id = med.id
        finally:
            db.close()
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": self.branch,
                                                           "items": [{"medicine_id": med_id, "quantity": 2}],
                                                           "payment_method": "cash", "amount_paid": 10000})
        self.assertEqual(sale.status_code, 200, sale.text)
        r = self.call("admin", "POST", f"/api/sales/{sale.json()['id']}/refund", {})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            bid = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med_id,
                                                 MedicineBatch.branch_id == self.branch).first().id
        finally:
            db.close()
        r = self.call("admin", "POST", "/api/returns", {"items": [{"medicine_id": med_id, "quantity": 1, "batch_id": bid}],
                                                          "refund_method": "cash", "reason": "customer came back without the invoice"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "return_quantity_exceeds_sales")

    def test_return_invoice_without_old_sale(self):
        # This is a stand-alone return (no invoice link), bounded by actual branch sales.
        if self.call("admin", "GET", "/api/shifts/current").json().get("shift") is None:
            self.assertEqual(self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 100}).status_code, 200)

        db = SessionLocal()
        try:
            med = Medicine(
                name_en="No Invoice Return Test",
                name_ar="اختبار مرتجع بدون فاتورة",
                barcode="PHC-RET-NOINVOICE-01",
                purchase_price=10.0,
                selling_price=50.0,
                min_stock=0,
                strips_per_box=2,
                tablets_per_strip=10,
            )
            db.add(med)
            db.flush()
            batch = MedicineBatch(
                medicine_id=med.id,
                branch_id=self.branch,
                batch_number="RET-SOURCE-01",
                expiry_date=clock_today() + timedelta(days=30),
                quantity=10,
                loose_units=0,
                initial_quantity=10,
                purchase_price=10.0,
                status="active",
            )
            db.add(batch)
            db.commit()
            med_id, batch_id, price = med.id, batch.id, med.selling_price
        finally:
            db.close()

        sale = self.call("assistant", "POST", "/api/sales", {
            "branch_id": self.branch,
            "items": [{"medicine_id": med_id, "quantity": 5, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        })
        self.assertEqual(sale.status_code, 200, sale.text)
        qty0 = self.batch_qty(batch_id)
        before = self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]["expected_cash"]

        body = {"items": [{"medicine_id": med_id, "quantity": 2, "batch_id": batch_id}], "refund_method": "cash", "reason": "customer came back"}
        large = self.call("assistant", "POST", "/api/returns", {
            "items": [{"medicine_id": med_id, "quantity": 5, "batch_id": batch_id}],
            "refund_method": "cash",
        })
        # above the owner's limit the return waits for the owner instead of executing (the approval request, #1257)
        self.assertEqual(large.status_code, 200, large.text)
        self.assertTrue(large.json().get("pending"), large.text)

        self.assertEqual(self.call("delivery", "POST", "/api/returns", body).status_code, 403)
        r = self.call("assistant", "POST", "/api/returns", body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["refund_amount"], round(price * 2, 2), places=2)
        self.assertIsNone(r.json()["sale_id"])
        self.assertEqual(self.batch_qty(batch_id), qty0 + 2)

        too_many = self.call("assistant", "POST", "/api/returns", {
            "items": [{"medicine_id": med_id, "quantity": 4, "batch_id": batch_id}],
        })
        self.assertEqual(too_many.status_code, 409, too_many.text)
        self.assertEqual(too_many.json()["code"], "return_quantity_exceeds_sales")

        too_expensive = self.call("pharmacist", "POST", "/api/returns", {
            "items": [{"medicine_id": med_id, "quantity": 1, "batch_id": batch_id, "unit_price": 151}],
        })
        self.assertEqual(too_expensive.status_code, 409, too_expensive.text)
        self.assertEqual(too_expensive.json()["code"], "return_amount_exceeds_sales")

        after = self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]["expected_cash"]
        self.assertAlmostEqual(after, before - round(price * 2, 2), places=2)
        # The assistant cannot change the price, the pharmacist can use a lower amount.
        cheap = {"items": [{"medicine_id": med_id, "quantity": 1, "batch_id": batch_id, "unit_price": 0.5}]}
        self.assertEqual(self.call("assistant", "POST", "/api/returns", cheap).status_code, 403)
        r = self.call("pharmacist", "POST", "/api/returns", cheap)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["refund_amount"], 0.5, places=2)
        # A customer can hand back a box that has since expired: the return is accepted, and the lot it lands in
        # stays expired so the shelf never sells it (#2054). Refusing it pushed the box onto a sellable lot.
        old = {"items": [{"medicine_id": med_id, "quantity": 1, "batch_number": "OLD1", "expiry_date": "2020-01-01"}]}
        r = self.call("admin", "POST", "/api/returns", old)
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            lot = (db.query(MedicineBatch)
                   .filter(MedicineBatch.medicine_id == med_id, MedicineBatch.batch_number == "OLD1")
                   .one())
            self.assertEqual("expired", lot.status, "the returned expired lot must not be reactivated")
            self.assertEqual(1, lot.quantity)
            old_id = lot.id
        finally:
            db.close()
        # and the shelf does not sell out of it
        sold = self.call("assistant", "POST", "/api/sales", {
            "branch_id": self.branch,
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
            "payment_method": "cash", "amount_paid": 1000,
        })
        self.assertEqual(sold.status_code, 200, sold.text)
        self.assertEqual(self.batch_qty(old_id), 1, "an expired lot is not sold from")
        new = {"items": [{"medicine_id": med_id, "quantity": 1, "batch_number": "RET-NEW", "expiry_date": "2030-01-01"}], "refund_method": "card"}
        self.assertEqual(self.call("shift_manager", "POST", "/api/returns", new).status_code, 200)
        remaining_over = self.call("assistant", "POST", "/api/returns", {
            "items": [{"medicine_id": med_id, "quantity": 3, "batch_id": batch_id}],
        })
        self.assertEqual(remaining_over.status_code, 409, remaining_over.text)
        self.assertEqual(remaining_over.json()["code"], "return_quantity_exceeds_sales")
        bad = {"items": [{"medicine_id": med_id, "quantity": 1}], "refund_method": "gold"}
        self.assertEqual(self.call("admin", "POST", "/api/returns", bad).status_code, 400)



if __name__ == "__main__":
    unittest.main()
