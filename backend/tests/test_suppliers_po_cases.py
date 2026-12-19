"""Suppliers and purchase orders: behavior cases (happy path, negative, edge, permissions, i18n).
Isolated temporary SQLite database; every test makes its own supplier so cases do not depend on each other."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_supcases_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'supcases.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, PurchaseOrder, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from tests.support import login_headers  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "assistant": ("assistant", "assist123"),
    "cashier": ("cashier", "cash123"),
    "inventory": ("inventory", "inv123"),
}
AR = {"Accept-Language": "ar"}
EXPIRY = (clock.today() + timedelta(days=400)).isoformat()


class SuppliersPoCases(unittest.TestCase):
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
        cls.h = login_headers(cls.c, LOGINS)
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None, extra=None):
        return self.c.request(method, path, json=body, headers={**self.h[role], **(extra or {})})

    def mk_supplier(self, **over):
        type(self).n += 1
        body = {"name_en": f"Cases Supplier {self.n}", "name_ar": f"مورد حالات {self.n}", **over}
        r = self.call("admin", "POST", "/api/suppliers", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def mk_po(self, sid, qty=10, cost=25.0, role="admin"):
        r = self.call(role, "POST", "/api/purchases", {
            "supplier_id": sid, "branch_id": self.branch_id,
            "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def item_id(self, po_id):
        rows = self.call("admin", "GET", "/api/purchases?limit=1000").json()
        return next(p for p in rows if p["id"] == po_id)["items"][0]["id"]

    def receive(self, po_id, qty, batch, role="admin", expiry=EXPIRY, item_id=None):
        return self.call(role, "POST", f"/api/purchases/{po_id}/receive", {"items": [{
            "item_id": item_id or self.item_id(po_id), "quantity_received": qty,
            "batch_number": batch, "expiry_date": expiry}]})

    def supplier(self, sid):
        rows = self.call("admin", "GET", "/api/suppliers?include_inactive=true").json()
        return next(s for s in rows if s["id"] == sid)

    # ---- suppliers: master data ----
    def test_01_create_trims_names_and_applies_defaults(self):
        sid = self.mk_supplier(name_en="  Trim Co  ", name_ar="  شركة  ")
        s = self.supplier(sid)
        self.assertEqual((s["name_en"], s["name_ar"]), ("Trim Co", "شركة"))
        self.assertEqual(s["payment_terms"], "Net 30")
        self.assertEqual((s["balance_due"], s["po_count"], s["total_purchased"], s["is_active"]), (0, 0, 0, True))

    def test_02_create_rejects_blank_and_overlong_names(self):
        for body in ({"name_en": "   ", "name_ar": "x"}, {"name_en": "x", "name_ar": ""}, {"name_en": "x" * 151, "name_ar": "x"}):
            self.assertEqual(self.call("admin", "POST", "/api/suppliers", body).status_code, 422, body)

    def test_03_supplier_writes_are_role_guarded(self):
        body = {"name_en": "Nope", "name_ar": "لا"}
        for role in ("cashier", "assistant"):
            self.assertEqual(self.call(role, "POST", "/api/suppliers", body).status_code, 403, role)
        # the pharmacist absorbed the old inventory manager, so it may manage suppliers
        self.assertEqual(self.call("pharmacist", "POST", "/api/suppliers", body).status_code, 200)
        self.assertEqual(self.call("inventory", "POST", "/api/suppliers", {"name_en": "Inv Made", "name_ar": "مخزن"}).status_code, 200)

    def test_04_update_is_partial_and_checks_etag(self):
        sid = self.mk_supplier(phone="0100")
        etag = self.supplier(sid)["etag"]
        r = self.call("admin", "PUT", f"/api/suppliers/{sid}", {"contact_person": "Mona"}, {"If-Match": etag})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["contact_person"], r.json()["phone"]), ("Mona", "0100"))
        stale = self.call("admin", "PUT", f"/api/suppliers/{sid}", {"phone": "0200"}, {"If-Match": etag})
        self.assertEqual(stale.status_code, 412)
        self.assertEqual(self.supplier(sid)["phone"], "0100")

    def test_05_update_rejects_blank_name_and_unknown_supplier(self):
        sid = self.mk_supplier()
        self.assertEqual(self.call("admin", "PUT", f"/api/suppliers/{sid}", {"name_en": "  "}).status_code, 422)
        self.assertEqual(self.call("admin", "PUT", "/api/suppliers/999999", {"phone": "1"}).status_code, 404)

    def test_06_deactivate_hides_from_default_list_and_blocks_new_orders(self):
        sid = self.mk_supplier()
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{sid}/deactivate").status_code, 200)
        ids = [s["id"] for s in self.call("admin", "GET", "/api/suppliers").json()]
        self.assertNotIn(sid, ids)
        ids_all = [s["id"] for s in self.call("admin", "GET", "/api/suppliers?include_inactive=true").json()]
        self.assertIn(sid, ids_all)
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id,
                      "items": [{"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 1}]})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "supplier_inactive"))
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{sid}/deactivate").json()["code"], "supplier_already_inactive")
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{sid}/reactivate").status_code, 200)

    def test_07_include_inactive_needs_supplier_access(self):
        sid = self.mk_supplier()
        self.call("admin", "POST", f"/api/suppliers/{sid}/deactivate")
        ids = [s["id"] for s in self.call("pharmacist", "GET", "/api/suppliers?include_inactive=true").json()]
        self.assertIn(sid, ids, "the pharmacist is the old inventory manager and may see inactive suppliers")
        self.assertEqual(self.call("assistant", "GET", "/api/suppliers?include_inactive=true").status_code, 403)

    # ---- purchase orders ----
    def test_10_create_po_total_status_and_number(self):
        sid = self.mk_supplier()
        r = self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id, "items": [
            {"medicine_id": self.med_id, "quantity_ordered": 3, "unit_cost": 10.10},
            {"medicine_id": self.med_id, "quantity_ordered": 2, "unit_cost": 0.05}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total_amount"], 30.4)
        self.assertRegex(r.json()["po_number"], r"^PO-\d{4}-\d{4}$")
        self.assertEqual(r.json()["approval_status"], "approved")
        po = next(p for p in self.call("admin", "GET", "/api/purchases?limit=1000").json() if p["id"] == r.json()["id"])
        self.assertEqual((po["status"], po["paid_amount"]), ("pending", 0))
        self.assertEqual(self.supplier(sid)["balance_due"], 0, "ordering alone never creates a payable")

    def test_11_create_po_validation(self):
        sid = self.mk_supplier()
        base = {"supplier_id": sid, "branch_id": self.branch_id}
        line = {"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 1}
        cases = [
            ({**base, "items": []}, 400, "po_empty"),
            ({**base, "supplier_id": 999999, "items": [line]}, 404, "supplier_not_found"),
            ({**base, "branch_id": 999999, "items": [line]}, 404, "branch_not_found"),
            ({**base, "items": [{**line, "medicine_id": 999999}]}, 404, "medicine_not_found"),
            ({**base, "items": [{**line, "quantity_ordered": 0}]}, 422, None),
            ({**base, "items": [{**line, "quantity_ordered": -5}]}, 422, None),
            ({**base, "items": [{**line, "unit_cost": -1}]}, 422, None),
        ]
        for body, status, code in cases:
            r = self.call("admin", "POST", "/api/purchases", body)
            self.assertEqual(r.status_code, status, (body, r.text))
            if code:
                self.assertEqual(r.json()["code"], code)

    def test_12_create_po_permissions(self):
        sid = self.mk_supplier()
        self.assertEqual(self.call("cashier", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id,
                         "items": [{"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 1}]}).json()["code"], "purchasing_forbidden")
        self.assertEqual(self.call("pharmacist", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id,
                         "items": [{"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 1}]}).status_code, 200)

    def test_13_list_filters_by_status_and_pages_with_total_header(self):
        sid = self.mk_supplier()
        a, b = self.mk_po(sid), self.mk_po(sid)
        self.call("admin", "POST", f"/api/purchases/{b}/cancel")
        r = self.call("admin", "GET", "/api/purchases?status=cancelled&limit=1000")
        self.assertIn(b, [p["id"] for p in r.json()])
        self.assertNotIn(a, [p["id"] for p in r.json()])
        r1 = self.call("admin", "GET", "/api/purchases?limit=1&offset=0")
        self.assertEqual(len(r1.json()), 1)
        self.assertGreaterEqual(int(r1.headers["X-Total-Count"]), 2)
        self.assertEqual(self.call("admin", "GET", "/api/purchases?limit=0").status_code, 422)
        self.assertEqual(self.call("admin", "GET", "/api/purchases?offset=-1").status_code, 422)

    def test_14_receive_partial_then_rest_builds_balance_from_received_value(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=10, cost=20.0)
        r = self.receive(po, 4, "CASE-P1")
        self.assertEqual((r.status_code, r.json()["status"], r.json()["received_value"]), (200, "partial", 80.0))
        self.assertEqual(self.supplier(sid)["balance_due"], 80.0)
        r = self.receive(po, 6, "CASE-P2")
        self.assertEqual((r.json()["status"], self.supplier(sid)["balance_due"]), ("received", 200.0))
        self.assertEqual(self.receive(po, 1, "CASE-P3").json()["code"], "po_status_invalid")

    def test_15_receive_negative_cases(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=5)
        for qty, batch, exp, code in [
            (6, "CASE-N1", EXPIRY, "po_receive_exceeds_remaining"),
            (1, "CASE-N2", clock.today().isoformat(), "batch_expired"),
            (1, "   ", EXPIRY, "batch_number_required"),
        ]:
            r = self.receive(po, qty, batch, expiry=exp)
            self.assertEqual((r.status_code, r.json()["code"]), (400, code), (batch, r.text))
        self.assertEqual(self.receive(po, 1, "CASE-N3", item_id=999999).json()["code"], "po_item_not_found")
        self.assertEqual(self.receive(po, 0, "CASE-N4").status_code, 422)
        self.assertEqual(self.supplier(sid)["balance_due"], 0, "refused receipts change nothing")

    def test_16_receive_rejects_item_from_another_po(self):
        sid = self.mk_supplier()
        po_a, po_b = self.mk_po(sid), self.mk_po(sid)
        r = self.receive(po_a, 1, "CASE-X1", item_id=self.item_id(po_b))
        self.assertEqual((r.status_code, r.json()["code"]), (404, "po_item_not_found"))

    def test_17b_receiving_a_lot_in_another_case_pours_into_the_same_batch(self):
        """The lot number is the same number however the supplier typed it: the rest of it merges (#1468)."""
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=10)
        self.assertEqual(self.receive(po, 2, "CASE-LC1").status_code, 200)
        r = self.receive(po, 2, "case-lc1")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(MedicineBatch.batch_number.ilike("case-lc1")).all()
            self.assertEqual([(b.batch_number, b.quantity) for b in rows], [("CASE-LC1", 4)])
        finally:
            db.close()

    def test_17_the_same_lot_twice_in_one_request_is_one_batch(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=10)
        it = self.item_id(po)
        r = self.call("admin", "POST", f"/api/purchases/{po}/receive", {"items": [
            {"item_id": it, "quantity_received": 2, "batch_number": "CASE-D1", "expiry_date": EXPIRY},
            {"item_id": it, "quantity_received": 2, "batch_number": "CASE-D1", "expiry_date": EXPIRY}]})
        # the same lot twice in one request is one batch with both lines added, not a second row (#1468)
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(MedicineBatch.batch_number == "CASE-D1").all()
            self.assertEqual([(b.quantity, b.initial_quantity) for b in rows], [(4, 4)])
        finally:
            db.close()

    def test_18_receive_permissions(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid)
        self.assertEqual(self.receive(po, 1, "CASE-R1", role="cashier").json()["code"], "purchasing_forbidden")
        self.assertEqual(self.receive(po, 1, "CASE-R2", role="pharmacist").status_code, 200)

    def test_19_approval_gate_blocks_receive_until_admin_approves(self):
        self.call("admin", "PUT", "/api/settings", {"settings": {"po_approval_limit": "100"}})
        try:
            sid = self.mk_supplier()
            r = self.call("pharmacist", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id,
                          "items": [{"medicine_id": self.med_id, "quantity_ordered": 10, "unit_cost": 50}]})
            po = r.json()["id"]
            self.assertEqual(r.json()["approval_status"], "awaiting_approval")
            self.assertEqual(self.receive(po, 1, "CASE-A1").json()["code"], "po_awaiting_approval")
            self.assertEqual(self.call("pharmacist", "POST", f"/api/purchases/{po}/approve").status_code, 403)
            self.assertEqual(self.call("admin", "POST", f"/api/purchases/{po}/approve").status_code, 200)
            self.assertEqual(self.call("admin", "POST", f"/api/purchases/{po}/approve").json()["code"], "po_not_awaiting_approval")
            self.assertEqual(self.receive(po, 1, "CASE-A1").status_code, 200)
            # an order exactly at the limit does not need approval; admin never does
            at_limit = self.call("pharmacist", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id,
                                 "items": [{"medicine_id": self.med_id, "quantity_ordered": 2, "unit_cost": 50}]})
            self.assertEqual(at_limit.json()["approval_status"], "approved")
            self.assertEqual(self.call("admin", "POST", "/api/purchases", {"supplier_id": sid, "branch_id": self.branch_id,
                             "items": [{"medicine_id": self.med_id, "quantity_ordered": 100, "unit_cost": 100}]}).json()["approval_status"], "approved")
        finally:
            self.call("admin", "PUT", "/api/settings", {"settings": {"po_approval_limit": "0"}})

    def test_20_cancel_pending_cancelled_twice_and_permissions(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid)
        self.assertEqual(self.call("cashier", "POST", f"/api/purchases/{po}/cancel").status_code, 403)
        r = self.call("admin", "POST", f"/api/purchases/{po}/cancel")
        self.assertEqual((r.status_code, r.json()["reversed_value"]), (200, 0))
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{po}/cancel").json()["code"], "po_already_cancelled")
        self.assertEqual(self.receive(po, 1, "CASE-C1").json()["code"], "po_status_invalid")
        self.assertEqual(self.call("admin", "POST", "/api/purchases/999999/cancel").status_code, 404)

    def test_21_cancel_received_po_reverses_stock_and_balance(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=5, cost=10.0)
        self.receive(po, 5, "CASE-V1")
        self.assertEqual(self.supplier(sid)["balance_due"], 50.0)
        r = self.call("admin", "POST", f"/api/purchases/{po}/cancel")
        self.assertEqual((r.status_code, r.json()["reversed_value"]), (200, 50.0))
        self.assertEqual(self.supplier(sid)["balance_due"], 0)

    # ---- payments, returns, statement ----
    def test_30_payments_are_owner_only_and_bounded(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=10, cost=10.0)
        self.receive(po, 10, "CASE-M1")
        for role in ("pharmacist", "inventory", "cashier"):
            self.assertEqual(self.call(role, "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 1}).status_code, 403, role)
        pay = lambda amt, **kw: self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": amt, **kw})
        self.assertEqual(pay(0).status_code, 422)
        self.assertEqual(pay(-5).status_code, 422)
        self.assertEqual(pay(100.01).json()["code"], "payment_exceeds_balance")
        self.assertEqual(pay(30).json()["new_balance_due"], 70.0)
        self.assertEqual(pay(70).json()["new_balance_due"], 0)
        self.assertEqual(pay(1).json()["code"], "supplier_no_balance")

    def test_31_po_linked_payment_clears_only_that_po(self):
        sid = self.mk_supplier()
        a, b = self.mk_po(sid, qty=1, cost=100.0), self.mk_po(sid, qty=1, cost=50.0)
        self.receive(a, 1, "CASE-L1")
        self.receive(b, 1, "CASE-L2")
        r = self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "purchase_order_id": b, "amount": 60})
        self.assertEqual(r.json()["code"], "payment_exceeds_po_balance")
        self.assertEqual(self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "purchase_order_id": b, "amount": 50}).status_code, 200)
        rows = {p["id"]: p for p in self.call("admin", "GET", "/api/purchases?limit=1000").json()}
        self.assertEqual((rows[a]["paid_amount"], rows[b]["paid_amount"]), (0, 50.0))
        self.assertEqual(self.supplier(sid)["balance_due"], 100.0)

    def test_32_payment_against_wrong_supplier_or_unreceived_po(self):
        s1, s2 = self.mk_supplier(), self.mk_supplier()
        po1, po2 = self.mk_po(s1, cost=10.0), self.mk_po(s2, cost=10.0)
        self.receive(po2, 10, "CASE-W1")
        self.receive(po1, 1, "CASE-W2")
        r = self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": s1, "purchase_order_id": po2, "amount": 1})
        self.assertEqual(r.json()["code"], "po_wrong_supplier")
        s3 = self.mk_supplier()
        pend = self.mk_po(s3)
        self.receive(self.mk_po(s3, cost=5.0), 1, "CASE-W3")
        r = self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": s3, "purchase_order_id": pend, "amount": 1})
        self.assertEqual(r.json()["code"], "po_nothing_received")

    def test_33_payment_rounds_to_piasters_and_rejects_sub_piaster(self):
        sid = self.mk_supplier()
        self.receive(self.mk_po(sid, qty=1, cost=10.0), 1, "CASE-Q1")
        r = self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 0.004})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "payment_amount_too_small"))
        self.assertEqual(self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 0.1}).json()["new_balance_due"], 9.9)

    def test_34_return_to_supplier_rules(self):
        sid = self.mk_supplier()
        other = self.mk_supplier()
        po = self.mk_po(sid, qty=10, cost=10.0)
        self.receive(po, 10, "CASE-T1")
        db = SessionLocal()
        try:
            bid = db.query(MedicineBatch.id).filter(MedicineBatch.batch_number == "CASE-T1").scalar()
        finally:
            db.close()
        ret = lambda s, q, role="admin": self.call(role, "POST", f"/api/suppliers/{s}/returns", {"batch_id": bid, "quantity": q, "reason": "damaged"})
        self.assertEqual(ret(sid, 1, "inventory").status_code, 403)
        self.assertEqual(ret(other, 1).json()["code"], "batch_wrong_supplier")
        self.assertEqual(ret(sid, 11).json()["code"], "batch_quantity_insufficient")
        self.assertEqual(ret(sid, 0).status_code, 422)
        r = ret(sid, 4)
        self.assertEqual((r.json()["amount"], r.json()["applied_to_balance"], r.json()["new_balance_due"]), (40.0, 40.0, 60.0))
        r = ret(sid, 6)
        self.assertEqual(r.json()["new_balance_due"], 0)
        self.assertEqual(ret(sid, 1).json()["code"], "batch_not_returnable")
        notes = self.call("admin", "GET", f"/api/suppliers/{sid}/credit-notes").json()
        self.assertEqual(len(notes), 2)

    def test_35_statement_and_payments_list(self):
        sid = self.mk_supplier()
        self.receive(self.mk_po(sid, qty=2, cost=10.0), 2, "CASE-S1")
        self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 5, "reference_no": "R-1"})
        st = self.call("admin", "GET", f"/api/suppliers/{sid}/statement").json()
        self.assertEqual((st["balance_due"], st["total_purchased"], st["total_paid"]), (15.0, 20.0, 5.0))
        pays = self.call("admin", "GET", f"/api/suppliers/{sid}/payments").json()
        self.assertEqual((len(pays), pays[0]["reference_no"], pays[0]["po_number"]), (1, "R-1", None))
        for path in ("statement", "payments", "credit-notes", "returnable-batches", "price-history"):
            self.assertEqual(self.call("admin", "GET", f"/api/suppliers/999999/{path}").status_code, 404, path)

    def test_36_returnable_batches_lists_only_stock_left(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=3, cost=10.0)
        self.receive(po, 3, "CASE-B1")
        rows = self.call("admin", "GET", f"/api/suppliers/{sid}/returnable-batches").json()
        self.assertEqual([(b["batch_number"], b["quantity"]) for b in rows], [("CASE-B1", 3)])
        self.assertEqual(self.call("cashier", "GET", f"/api/suppliers/{sid}/returnable-batches").status_code, 403)

    # ---- aging ----
    def test_40_aging_is_owner_only_and_current_for_fresh_receipt(self):
        sid = self.mk_supplier()
        self.receive(self.mk_po(sid, qty=1, cost=40.0), 1, "CASE-G1")
        self.assertEqual(self.call("pharmacist", "GET", "/api/purchases/payables-aging").status_code, 403)
        e = next(x for x in self.call("admin", "GET", "/api/purchases/payables-aging").json()["suppliers"] if x["supplier_id"] == sid)
        self.assertEqual((e["buckets"]["current"], e["overdue_total"]), (40.0, 0))

    def test_41_balance_owed_to_an_inactive_supplier_still_shows_in_aging(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=1, cost=40.0)
        self.call("admin", "POST", f"/api/suppliers/{sid}/deactivate")  # allowed: balance is 0 and the PO is still pending
        self.assertEqual(self.receive(po, 1, "CASE-G2").status_code, 200)
        self.assertEqual(self.supplier(sid)["balance_due"], 40.0)
        ids = [x["supplier_id"] for x in self.call("admin", "GET", "/api/purchases/payables-aging").json()["suppliers"]]
        self.assertIn(sid, ids, "money still owed must not disappear from payables aging")

    # ---- i18n ----
    def test_50_errors_answer_in_arabic_when_asked(self):
        r = self.call("admin", "GET", "/api/suppliers/999999/statement", extra=AR)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "supplier_not_found")
        self.assertRegex(r.json()["detail"], r"[\u0600-\u06FF]")


if __name__ == "__main__":
    unittest.main()
