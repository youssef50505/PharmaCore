"""Suppliers, purchase orders, receiving into batches, supplier payments, and the
assistant-purchases toggle. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_purchases_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'purchases.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.models import Medicine, MedicineBatch, Notification, PurchaseOrder, Supplier, SupplierPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import assert_money_delta  # noqa: E402
from app.core import clock

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123")}
EXPIRY = (clock.today() + timedelta(days=365)).isoformat()


class PurchaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med_id = db.query(Medicine.id).first()[0]
            cls.branch_id = db.query(MedicineBatch.branch_id).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def mk_supplier(self, role="admin"):
        # class-level counter: `self.n += 1` would shadow it on the instance and every test would reuse
        # "Test Supplier 1" (the duplicate-name guard refuses that); the class name keeps shard mates unique
        type(self).n += 1
        r = self.call(role, "POST", "/api/suppliers",
                      {"name_en": f"Test Supplier {type(self).__name__} {type(self).n}",
                       "name_ar": f"مورد {type(self).__name__} {type(self).n}"})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def mk_po(self, supplier_id, qty=10, cost=25.0, role="admin"):
        r = self.call(role, "POST", "/api/purchases",
                      {"supplier_id": supplier_id, "branch_id": self.branch_id,
                       "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def po(self, po_id):
        r = self.call("admin", "GET", "/api/purchases")
        return next(p for p in r.json() if p["id"] == po_id)

    def supplier(self, sid):
        r = self.call("admin", "GET", "/api/suppliers")
        return next(s for s in r.json() if s["id"] == sid)

    def receive(self, po_id, qty, role="admin", batch="B1", expiry=EXPIRY):
        item_id = self.po(po_id)["items"][0]["id"]
        return self.call(role, "POST", f"/api/purchases/{po_id}/receive",
                         {"items": [{"item_id": item_id, "quantity_received": qty,
                                     "batch_number": batch, "expiry_date": expiry}]})

    def test_01_supplier_create_list_and_role_guard(self):
        sid = self.mk_supplier()
        s = self.supplier(sid)
        self.assertEqual(s["balance_due"], 0.0)
        self.assertEqual(s["po_count"], 0)
        # pharmacist absorbed the inventory manager: he can create suppliers now
        r = self.call("pharmacist", "POST", "/api/suppliers", {"name_en": "Nope", "name_ar": "Nope"})
        self.assertEqual(r.status_code, 200)

    def test_02_receive_full_updates_status_balance_and_batch(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=10, cost=25.0)
        r = self.receive(po_id, 10, batch="BFULL")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "received")
        po = self.po(po_id)
        self.assertEqual(po["status"], "received")
        self.assertIsNotNone(po["received_date"])
        self.assertEqual(self.supplier(sid)["balance_due"], 250.0)
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.purchase_order_id == po_id).one()
            self.assertEqual(b.quantity, 10)
            self.assertEqual(b.status, "active")
            self.assertEqual(b.batch_number, "BFULL")
        finally:
            db.close()

    def test_03_receive_partial_then_remainder(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=8, cost=10.0)
        r = self.receive(po_id, 3, batch="BP1")
        self.assertEqual(r.json()["status"], "partial")
        self.assertEqual(self.supplier(sid)["balance_due"], 30.0)
        r = self.receive(po_id, 5, batch="BP2")
        self.assertEqual(r.json()["status"], "received")
        self.assertEqual(self.supplier(sid)["balance_due"], 80.0)

    def test_04_receive_rejections(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=5, cost=10.0)
        self.assertEqual(self.receive(po_id, 6).status_code, 400)          # over-receive
        self.assertEqual(self.receive(po_id, 5, expiry=clock.today().isoformat()).status_code, 400)  # expired
        self.assertEqual(self.receive(po_id, 5, batch="   ").status_code, 400)                      # blank batch
        self.assertEqual(self.po(po_id)["status"], "pending")              # nothing received
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)

    def test_06_cancel_racing_a_sale_keeps_the_sold_stock(self):
        # a sale committed on another worker while the cancel was reading its batches must not be wiped by the
        # absolute zeroing: the cancel refuses (stock moved, or a lost race) and the remaining stock stays
        from app.modules.purchasing import purchases_service
        from app.shared.services import atomic_deduct_batch

        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=5, cost=10.0)
        self.assertEqual(self.receive(po_id, 5, batch="BRACE").status_code, 200)
        db = SessionLocal()
        try:
            bid = db.query(MedicineBatch).filter(MedicineBatch.purchase_order_id == po_id).one().id
        finally:
            db.close()

        s1 = SessionLocal()
        try:
            # hold the object: the identity map is weak, so an unreferenced read is garbage-collected and the
            # cancel silently sees the fresh row, hiding the race this test pins
            s1._stale_batch = s1.get(MedicineBatch, bid)  # the cancel transaction's early read: 5 boxes
            s2 = SessionLocal()
            try:
                atomic_deduct_batch(s2, bid, 2)  # a POS sale commits on another worker: 5 -> 3
                s2.commit()
            finally:
                s2.close()
            admin = s1.query(User).filter(User.username == "admin").first()
            with self.assertRaises(ApiError) as ctx:
                purchases_service.cancel_purchase_order(po_id, s1, admin)
            self.assertIn(ctx.exception.status_code, (400, 409))  # moved stock or a lost race: refused, never wiped
        finally:
            s1.close()
        db = SessionLocal()
        try:
            self.assertEqual(db.get(MedicineBatch, bid).quantity, 3)  # the sale is kept
        finally:
            db.close()
        self.assertEqual(self.po(po_id)["status"], "received")  # not cancelled

    def test_05_cancel_pending_then_received_po_reverses(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=4, cost=15.0)
        r = self.call("admin", "POST", f"/api/purchases/{po_id}/cancel")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.po(po_id)["status"], "cancelled")
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{po_id}/cancel").status_code, 400)

        po_id2 = self.mk_po(sid, qty=4, cost=15.0)
        self.receive(po_id2, 4, batch="BC")
        self.assertEqual(self.supplier(sid)["balance_due"], 60.0)
        r = self.call("admin", "POST", f"/api/purchases/{po_id2}/cancel")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["reversed_value"], 60.0)
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.purchase_order_id == po_id2).one()
            self.assertEqual(b.quantity, 0)
            self.assertEqual(b.status, "returned")
        finally:
            db.close()

    def test_06_supplier_payments_rules(self):
        sid = self.mk_supplier()
        other_sid = self.mk_supplier()
        other_po = self.mk_po(other_sid, qty=1, cost=5.0)
        po_id = self.mk_po(sid, qty=10, cost=20.0)
        self.receive(po_id, 10, batch="BPAY")
        self.assertEqual(self.supplier(sid)["balance_due"], 200.0)

        pay = lambda body: self.call("admin", "POST", "/api/suppliers/payments", body)
        # payment tied to another supplier's PO is rejected
        self.assertEqual(pay({"supplier_id": sid, "purchase_order_id": other_po, "amount": 50}).status_code, 400)
        # overpayment is rejected
        self.assertEqual(pay({"supplier_id": sid, "amount": 250}).status_code, 400)
        # partial payment reduces balance and tracks the PO
        r = pay({"supplier_id": sid, "purchase_order_id": po_id, "amount": 120})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["new_balance_due"], 80.0)
        self.assertEqual(self.po(po_id)["paid_amount"], 120.0)
        # pay the rest, then any further payment is rejected (no outstanding balance)
        self.assertEqual(pay({"supplier_id": sid, "amount": 80}).status_code, 200)
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)
        self.assertEqual(pay({"supplier_id": sid, "amount": 1}).status_code, 400)

    def test_07_assistant_purchases_toggle(self):
        sid = self.mk_supplier()
        body = {"supplier_id": sid, "branch_id": self.branch_id,
                "items": [{"medicine_id": self.med_id, "quantity_ordered": 2, "unit_cost": 10.0}]}
        # toggle off (default): the assistant is blocked
        self.assertEqual(self.call("assistant", "POST", "/api/purchases", body).status_code, 403)
        # owner enables the assistant toggle
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"assistant_can_purchase": "true"}})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("assistant", "POST", "/api/purchases", body)
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        self.assertEqual(self.receive(po_id, 2, role="assistant", batch="BA").status_code, 200)
        # toggle back off
        self.call("admin", "PUT", "/api/settings", {"settings": {"assistant_can_purchase": "false"}})
        self.assertEqual(self.call("assistant", "POST", "/api/purchases", body).status_code, 403)

    def test_08_pharmacist_still_purchases(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=2, cost=10.0, role="pharmacist")
        self.assertEqual(self.receive(po_id, 2, role="pharmacist", batch="BPH").status_code, 200)
        # supplier money stays owner-only even after the role fold (owner decision)
        r = self.call("pharmacist", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 5})
        self.assertEqual(r.status_code, 403)

    def test_09_supplier_update(self):
        sid = self.mk_supplier()
        r = self.call("admin", "PUT", f"/api/suppliers/{sid}",
                      {"phone": "01000000000", "payment_terms": "Net 60", "contact_person": "New Person"})
        self.assertEqual(r.status_code, 200, r.text)
        s = self.supplier(sid)
        self.assertEqual(s["phone"], "01000000000")
        self.assertEqual(s["payment_terms"], "Net 60")
        self.assertEqual(s["contact_person"], "New Person")
        # untouched fields stay
        self.assertTrue(s["name_en"].startswith("Test Supplier"))
        self.assertEqual(self.call("pharmacist", "PUT", f"/api/suppliers/{sid}", {"phone": "1"}).status_code, 200)  # pharmacist absorbed the inventory manager
        self.assertEqual(self.call("admin", "PUT", "/api/suppliers/999999", {"phone": "1"}).status_code, 404)

    def test_10_deactivate_reactivate(self):
        sid = self.mk_supplier()
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/deactivate")
        self.assertEqual(r.status_code, 200, r.text)
        # hidden from the active list
        self.assertNotIn(sid, [x["id"] for x in self.call("admin", "GET", "/api/suppliers").json()])
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{sid}/deactivate").status_code, 400)
        # admin can still see inactive suppliers with include_inactive; pharmacist cannot
        ids = [x["id"] for x in self.call("admin", "GET", "/api/suppliers?include_inactive=true").json()]
        self.assertIn(sid, ids)
        ids = [x["id"] for x in self.call("pharmacist", "GET", "/api/suppliers?include_inactive=true").json()]
        self.assertIn(sid, ids)  # pharmacist absorbed the inventory manager
        r = self.call("admin", "POST", f"/api/suppliers/{sid}/reactivate")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(sid, [x["id"] for x in self.call("admin", "GET", "/api/suppliers").json()])
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{sid}/reactivate").status_code, 400)
        # deactivation is blocked while a balance is outstanding
        sid2 = self.mk_supplier()
        po_id = self.mk_po(sid2, qty=2, cost=10.0)
        self.receive(po_id, 2, batch="BDEACT")
        r = self.call("admin", "POST", f"/api/suppliers/{sid2}/deactivate")
        self.assertEqual(r.status_code, 400, r.text)
        # pharmacist absorbed the inventory manager: same business 400 as the admin, not a role 403
        self.assertEqual(self.call("pharmacist", "POST", f"/api/suppliers/{sid2}/deactivate").status_code, 400)

    def test_11_payments_list_and_statement(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=10, cost=30.0)
        self.receive(po_id, 10, batch="BSTMT")
        pay = lambda amt: self.call("admin", "POST", "/api/suppliers/payments",
                                    {"supplier_id": sid, "purchase_order_id": po_id, "amount": amt,
                                     "payment_method": "cash", "reference_no": f"R{amt}"})
        self.assertEqual(pay(100).status_code, 200)
        self.assertEqual(pay(50).status_code, 200)

        r = self.call("pharmacist", "GET", f"/api/suppliers/{sid}/payments")
        self.assertEqual(r.status_code, 200, r.text)
        pays = r.json()
        self.assertEqual(len(pays), 2)
        self.assertEqual([p["amount"] for p in pays], [50.0, 100.0])  # newest first
        self.assertEqual(pays[0]["reference_no"], "R50")
        self.assertTrue(pays[0]["paid_by_name"])

        r = self.call("admin", "GET", f"/api/suppliers/{sid}/statement")
        self.assertEqual(r.status_code, 200, r.text)
        st = r.json()
        self.assertEqual(st["total_purchased"], 300.0)
        self.assertEqual(st["total_paid"], 150.0)
        self.assertEqual(st["balance_due"], 150.0)
        self.assertEqual(len(st["purchase_orders"]), 1)
        self.assertEqual(st["purchase_orders"][0]["paid_amount"], 150.0)
        self.assertEqual(len(st["payments"]), 2)
        self.assertEqual(self.call("admin", "GET", "/api/suppliers/999999/statement").status_code, 404)
        self.assertEqual(self.call("admin", "GET", "/api/suppliers/999999/payments").status_code, 404)

    def test_12_seed_money_trail_is_consistent(self):
        """For every supplier: PO paid_amounts equal recorded supplier payments, and the
        statement totals agree with the supplier balance."""
        db = SessionLocal()
        try:
            for sup in db.query(Supplier).all():
                po_paid = sum(
                    (p.paid_amount for p in db.query(PurchaseOrder)
                     .filter(PurchaseOrder.supplier_id == sup.id, PurchaseOrder.status != "cancelled").all()),
                    0.0,
                )
                pays = sum(
                    (p.amount for p in db.query(SupplierPayment)
                     .filter(SupplierPayment.supplier_id == sup.id, SupplierPayment.purchase_order_id.isnot(None)).all()),
                    0.0,
                )
                self.assertAlmostEqual(po_paid, pays, places=2, msg=f"supplier {sup.name_en}")
        finally:
            db.close()
        # the seeded partial payment shows up in the statement and the balance
        ibn = next(s for s in self.call("admin", "GET", "/api/suppliers").json() if "Ibnsina" in s["name_en"])
        st = self.call("admin", "GET", f"/api/suppliers/{ibn['id']}/statement").json()
        self.assertEqual(st["total_paid"], 8000.0)
        # the balance is what Ibnsina's own orders load minus what has been paid, so it is read off the statement's
        # orders instead of a typed figure: the seeded orders now carry the batches they supplied (#2082)
        expected = sum(Decimal(str(p["total_amount"])) for p in st["purchase_orders"]) - Decimal(str(st["total_paid"]))
        self.assertEqual(Decimal(str(st["balance_due"])), expected)
        self.assertEqual(st["purchase_orders"][0]["paid_amount"], 8000.0)
        self.assertEqual(len(st["payments"]), 1)

    def test_12b_seed_po_totals_match_line_items(self):
        db = SessionLocal()
        try:
            for po in db.query(PurchaseOrder).all():
                lines = sum(i.quantity_ordered * i.unit_cost for i in po.items)
                self.assertAlmostEqual(po.total_amount, lines, places=2, msg=po.po_number)
        finally:
            db.close()

    def test_13_purchases_export_report(self):
        r = self.call("admin", "GET", "/api/reports/export?report_type=purchases&fmt=pdf")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        r = self.call("admin", "GET", "/api/reports/export?report_type=purchases&fmt=xlsx")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("spreadsheetml", r.headers["content-type"])
        self.assertEqual(self.call("cashier", "GET", "/api/reports/export?report_type=purchases&fmt=pdf").status_code, 403)

    def test_14_a_second_receipt_of_the_same_lot_merges_into_that_batch(self):
        # #1468: the same printed lot arriving again is the rest of that lot, not a duplicate to refuse
        sid = self.mk_supplier()
        po1 = self.mk_po(sid, qty=3, cost=10.0)
        self.assertEqual(self.receive(po1, 3, batch="DUP-1").status_code, 200)
        po2 = self.mk_po(sid, qty=3, cost=10.0)
        r = self.receive(po2, 3, batch="DUP-1")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id,
                                                  MedicineBatch.batch_number == "DUP-1").all()
            self.assertEqual(len(rows), 1, "the remainder must pour into the batch already on the shelf")
            self.assertEqual(rows[0].quantity, 6)
        finally:
            db.close()
        # a different batch number on the same medicine is still its own batch
        po3 = self.mk_po(sid, qty=3, cost=10.0)
        self.assertEqual(self.receive(po3, 3, batch="DUP-2").status_code, 200)

    def test_15_payment_terms_parsing(self):
        from app.shared.services import payment_terms_days
        self.assertEqual(payment_terms_days("Net 30"), 30)
        self.assertEqual(payment_terms_days("Net 45"), 45)
        self.assertEqual(payment_terms_days("Cash on Delivery"), 0)
        self.assertEqual(payment_terms_days(""), 0)

    def test_16_payables_aging_and_overdue_alert(self):
        sid = self.mk_supplier()  # default payment_terms Net 30
        # the demo shop carries its own overdue delivery now, so every figure here is asserted as the change this test
        # is worth rather than as an absolute: our supplier's row may already hold a balance (#2082)
        _row = next((e for e in self.call("admin", "GET", "/api/purchases/payables-aging").json()["suppliers"]
                     if e["supplier_id"] == sid), None)
        _cur0 = float(_row["buckets"]["current"]) if _row else 0.0
        _over0 = float(_row["overdue_total"]) if _row else 0.0
        po_id = self.mk_po(sid, qty=10, cost=20.0)
        self.receive(po_id, 10, batch="BAGE")
        r = self.call("admin", "GET", "/api/purchases/payables-aging")
        self.assertEqual(r.status_code, 200, r.text)
        entry = next(e for e in r.json()["suppliers"] if e["supplier_id"] == sid)
        assert_money_delta(self, _cur0, entry["buckets"]["current"], 200.0, "the current bucket")
        assert_money_delta(self, _over0, entry["overdue_total"], 0.0, "the overdue total")
        self.assertEqual(entry["overdue_pos"], [])
        # not overdue: no alert
        db = SessionLocal()
        try:
            # the demo now carries a delivery from six weeks ago, so a payables alert may already exist: "no alert at
            # all" was a property of the fixture, not of the code. What this test means is that no alert names the
            # supplier it created, which is true whatever the seed holds (#2082)
            _name = next(x["name_en"] for x in self.call("admin", "GET", "/api/suppliers").json() if x["id"] == sid)
            _notes = db.query(Notification).filter(Notification.category == "payables_overdue").all()
            self.assertFalse([n for n in _notes if _name in (n.message_en or "")],
                             f"an overdue alert names {_name}, which is not overdue")
            # push the receipt 40 days into the past: due date (Net 30) passed 10 days ago
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == po_id).first()
            po.order_date = clock.today() - timedelta(days=40)
            po.received_date = clock.today() - timedelta(days=40)
            db.commit()
        finally:
            db.close()
        r = self.call("admin", "GET", "/api/purchases/payables-aging")
        entry = next(e for e in r.json()["suppliers"] if e["supplier_id"] == sid)
        assert_money_delta(self, _cur0, entry["buckets"]["current"], 0.0, "the current bucket")
        assert_money_delta(self, 0.0, entry["buckets"]["1-30"], 200.0, "the 1-30 bucket")
        assert_money_delta(self, _over0, entry["overdue_total"], 200.0, "the overdue total")
        self.assertEqual(entry["max_days_overdue"], 10)
        self.assertEqual(entry["overdue_pos"][0]["po_number"], self.po(po_id)["po_number"])
        self.assertGreaterEqual(r.json()["overdue_total"], entry["overdue_total"])
        # alert created once, not on every poll
        self.call("admin", "GET", "/api/purchases/payables-aging")
        db = SessionLocal()
        try:
            n = db.query(Notification).filter(Notification.category == "payables_overdue").all()
            self.assertEqual(len(n), 1)  # one alert per category, not one per poll
            self.assertIn(_name, n[0].message_en)  # ours is the longest overdue, so it is the one named
        finally:
            db.close()
        # pharmacist is not allowed
        self.assertEqual(self.call("pharmacist", "GET", "/api/purchases/payables-aging").status_code, 403)  # owner-only: supplier money

    def test_17_supplier_price_history(self):
        sid = self.mk_supplier()
        self.mk_po(sid, qty=5, cost=10.0)
        self.mk_po(sid, qty=5, cost=12.5)
        r = self.call("pharmacist", "GET", f"/api/suppliers/{sid}/price-history")
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()
        self.assertEqual(len(rows), 2)
        self.assertEqual([x["unit_cost"] for x in rows], [12.5, 10.0])  # newest PO first
        self.assertEqual(rows[0]["medicine_id"], self.med_id)
        r = self.call("admin", "GET", f"/api/suppliers/{sid}/price-history?medicine_id={self.med_id}")
        self.assertEqual(len(r.json()), 2)
        self.assertEqual(self.call("admin", "GET", "/api/suppliers/999999/price-history").status_code, 404)

    def test_18_supplier_return_credit_note(self):
        sid = self.mk_supplier()
        other = self.mk_supplier()
        po_id = self.mk_po(sid, qty=10, cost=20.0)
        self.receive(po_id, 10, batch="BRET")
        db = SessionLocal()
        try:
            batch_id = db.query(MedicineBatch).filter(MedicineBatch.purchase_order_id == po_id).one().id
        finally:
            db.close()
        ret = lambda s, q, **k: self.call(k.get("role", "admin"), "POST", f"/api/suppliers/{s}/returns",
                                          {"batch_id": batch_id, "quantity": q, "reason": k.get("reason", "recall")})
        rb = self.call("admin", "GET", f"/api/suppliers/{sid}/returnable-batches").json()
        self.assertEqual([b["batch_id"] for b in rb], [batch_id])
        self.assertEqual(rb[0]["quantity"], 10)
        self.assertEqual(ret(sid, 11).status_code, 400)            # more than in stock
        self.assertEqual(ret(other, 1).status_code, 400)           # wrong supplier
        self.assertEqual(ret(sid, 1, role="pharmacist").status_code, 403)  # supplier money stays owner-only after the fold
        r = ret(sid, 4)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["amount"], 80.0)
        self.assertEqual(r.json()["applied_to_balance"], 80.0)
        self.assertEqual(r.json()["new_balance_due"], 120.0)
        self.assertEqual(self.supplier(sid)["balance_due"], 120.0)
        # pay everything, then a return becomes unapplied credit and balance stays 0
        self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 120})
        r = ret(sid, 6)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["applied_to_balance"], 0.0)
        self.assertEqual(r.json()["unapplied_credit"], 120.0)
        self.assertEqual(self.supplier(sid)["balance_due"], 0.0)
        # batch now empty and returned
        self.assertEqual(ret(sid, 1).status_code, 400)
        notes = self.call("admin", "GET", f"/api/suppliers/{sid}/credit-notes").json()
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0]["unapplied_credit"], 120.0)
        self.assertNotEqual(notes[0]["credit_number"], notes[1]["credit_number"])


if __name__ == "__main__":
    unittest.main()

