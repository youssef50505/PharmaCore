"""A held invoice: the customer walks off to get cash and the till serves the next person.

Holding must not reserve stock and must not touch the drawer or the books - it is a saved cart, nothing more. When
the customer comes back the prices are checked again, because the catalogue may have moved while the cart waited.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_held_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'h.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, HeldInvoice, Medicine, Sale, Shift, ShiftMember, StockMovement, User  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos import held_service  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402
from app.shared.services import serialize_medicine  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class HeldInvoiceTests(unittest.TestCase):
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
                                            Medicine.controlled_class == "").first()
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharmacist", "pharma123")
        r = cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def cart(self, quantity=2, unit_price=None):
        return {"branch_id": 1, "payment_method": "cash", "amount_paid": 0,
                "items": [{"medicine_id": self.med_id, "quantity": quantity,
                           "unit_price": float(unit_price if unit_price is not None else self.price)}]}

    def hold(self, headers=None, **kwargs):
        return self.c.post("/api/held-invoices", headers=headers or self.pharm, json=self.cart(**kwargs))

    def held_list(self, headers=None):
        r = self.c.get("/api/held-invoices", headers=headers or self.pharm, params={"branch_id": 1})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def stock(self):
        db = SessionLocal()
        try:
            return serialize_medicine(db.get(Medicine, self.med_id), 1)["available_tablets"]
        finally:
            db.close()

    def drawer_cash(self):
        db = SessionLocal()
        try:
            return Decimal(str(shift_figures(db, db.get(Shift, self.shift_id))["expected_cash"]))
        finally:
            db.close()

    def test_a_holding_a_cart_moves_no_stock_and_no_money(self):
        stock, cash = self.stock(), self.drawer_cash()
        db = SessionLocal()
        try:
            sales, moves = db.query(Sale).count(), db.query(StockMovement).count()
        finally:
            db.close()

        r = self.hold()
        self.assertEqual(r.status_code, 200, r.text)
        held = r.json()
        self.assertEqual(held["status"], "held")
        self.assertEqual(held["item_count"], 2)
        self.assertEqual(Decimal(str(held["estimated_total"])), self.price * 2)
        self.assertEqual(held["shift_id"], self.shift_id)

        self.assertEqual(self.stock(), stock, "holding a cart reserved stock")
        self.assertEqual(self.drawer_cash(), cash, "holding a cart moved the drawer")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Sale).count(), sales, "holding a cart created an invoice")
            self.assertEqual(db.query(StockMovement).count(), moves, "holding a cart wrote a stock movement")
        finally:
            db.close()

        listed = self.held_list()
        self.assertIn(held["id"], [h["id"] for h in listed["held_invoices"]])
        row = [h for h in listed["held_invoices"] if h["id"] == held["id"]][0]
        self.assertEqual(row["item_count"], 2)
        self.assertTrue(row["created_by"]["en"], row)

    def test_b_resuming_re_prices_at_todays_price_and_hands_the_cart_back(self):
        r = self.hold(unit_price=self.price)
        self.assertEqual(r.status_code, 200, r.text)
        held_id = r.json()["id"]

        db = SessionLocal()
        try:
            med = db.get(Medicine, self.med_id)
            old_price = Decimal(str(med.selling_price))
            med.selling_price = float(old_price + Decimal("12.00"))
            db.commit()
            new_price = Decimal(str(med.selling_price))
        finally:
            db.close()

        res = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.pharm)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        line = body["sale_payload"]["items"][0]
        self.assertEqual(Decimal(str(line["unit_price"])), new_price,
                         "the resumed cart still carries the price it was held at")
        self.assertEqual(Decimal(str(body["estimate"]["total"])), new_price * 2)
        self.assertTrue(body["price_changes"], "the screen is not told the price moved while the cart waited")
        self.assertEqual(Decimal(str(body["price_changes"][0]["old_unit_price"])), old_price)
        self.assertEqual(Decimal(str(body["price_changes"][0]["new_unit_price"])), new_price)

        self.assertNotIn(held_id, [h["id"] for h in self.held_list()["held_invoices"]],
                         "a resumed cart is still on the held list")
        db = SessionLocal()
        try:
            self.assertEqual(db.get(HeldInvoice, held_id).status, "resumed")
        finally:
            db.close()

    def test_c_resuming_the_same_hold_twice_is_refused(self):
        held_id = self.hold().json()["id"]
        self.assertEqual(self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.pharm).status_code, 200)
        again = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.pharm)
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json()["code"], "held_invoice_decided")

    def test_d_discarding_needs_a_reason_and_leaves_an_audit_line(self):
        held_id = self.hold().json()["id"]
        bare = self.c.post(f"/api/held-invoices/{held_id}/discard", headers=self.pharm, json={"reason": "  "})
        self.assertEqual(bare.status_code, 422, bare.text)

        r = self.c.post(f"/api/held-invoices/{held_id}/discard", headers=self.pharm,
                        json={"reason": "customer changed his mind"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(held_id, [h["id"] for h in self.held_list()["held_invoices"]])
        db = SessionLocal()
        try:
            row = db.get(HeldInvoice, held_id)
            self.assertEqual(row.status, "discarded")
            self.assertEqual(row.discard_reason, "customer changed his mind")
            audit = db.query(AuditLog).filter(AuditLog.action == "HELD_INVOICE_DISCARDED",
                                              AuditLog.entity_id == str(held_id)).first()
            self.assertIsNotNone(audit, "discarding a held invoice left no audit line")
            self.assertIn("customer changed his mind", audit.details)
        finally:
            db.close()

    def test_e_a_hold_past_its_expiry_drops_off_the_list_with_an_audit_line(self):
        held_id = self.hold().json()["id"]
        db = SessionLocal()
        try:
            row = db.get(HeldInvoice, held_id)
            row.expires_at = clock.now() - timedelta(minutes=1)
            db.commit()
        finally:
            db.close()

        self.assertNotIn(held_id, [h["id"] for h in self.held_list()["held_invoices"]],
                         "an expired cart is still offered to the till")
        db = SessionLocal()
        try:
            self.assertEqual(db.get(HeldInvoice, held_id).status, "expired")
            audit = db.query(AuditLog).filter(AuditLog.action == "HELD_INVOICE_EXPIRED",
                                              AuditLog.entity_id == str(held_id)).first()
            self.assertIsNotNone(audit, "an expired hold left no audit line")
        finally:
            db.close()
        res = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.pharm)
        self.assertEqual(res.status_code, 409, res.text)


    def test_f_the_cart_a_resume_hands_back_is_the_cart_the_till_bills(self):
        """The whole point of the hold: what the till showed is what the sale charges, to the piaster."""
        stock, cash = self.stock(), self.drawer_cash()
        held = self.hold().json()
        res = self.c.post(f"/api/held-invoices/{held['id']}/resume", headers=self.pharm)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        sale = self.c.post("/api/sales", headers=self.pharm, json=body["sale_payload"])
        self.assertEqual(sale.status_code, 200, sale.text)
        self.assertEqual(Decimal(str(sale.json()["total_amount"])), Decimal(str(body["estimate"]["total"])),
                         "the completed sale does not charge what the resumed cart showed")
        self.assertEqual(Decimal(str(sale.json()["change_amount"])), Decimal("0.00"))
        self.assertEqual(self.drawer_cash() - cash, Decimal(str(body["estimate"]["total"])),
                         "the drawer does not hold what the held cart came to")
        self.assertEqual(self.stock(), stock - 2, "the sale did not take the stock it billed")


    def test_g_a_held_credit_sale_still_goes_on_the_customer_account(self):
        """A credit cart resumed at today's price must not come back as fully paid: the debt is the point of it."""
        r = self.c.post("/api/customers", headers=self.admin,
                        json={"name_en": "Held Credit", "phone": "01200099333", "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        customer_id = r.json()["id"]
        held = self.c.post("/api/held-invoices", headers=self.pharm, json={
            "branch_id": 1, "customer_id": customer_id, "payment_method": "credit", "amount_paid": 0,
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit_price": float(self.price)}]}).json()
        res = self.c.post(f"/api/held-invoices/{held['id']}/resume", headers=self.pharm)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(Decimal(str(body["sale_payload"]["amount_paid"])), Decimal("0.00"),
                         "the resumed credit cart is handed back as fully paid, so the customer's debt disappears")
        sale = self.c.post("/api/sales", headers=self.pharm, json=body["sale_payload"])
        self.assertEqual(sale.status_code, 200, sale.text)
        total = Decimal(str(sale.json()["total_amount"]))
        debt = self.c.get(f"/api/customers/{customer_id}/statement", headers=self.admin)
        self.assertEqual(debt.status_code, 200, debt.text)
        self.assertEqual(Decimal(str(debt.json()["current_debt_balance"])), total,
                         "the credit sale made from a held cart left no debt behind")

    def test_two_tills_do_not_get_the_same_held_cart(self):
        """A cart is resumed once. The second till read the row before the first till resumed it, so its own copy
        still says 'held' - the transition has to decide, not that read, or two tills each get the same cart and
        the customer's basket is billed twice."""
        held_id = self.hold().json()["id"]
        stale = SessionLocal()  # the second till, already holding its copy of the row
        try:
            row = stale.get(HeldInvoice, held_id)
            self.assertEqual(row.status, "held")
            user = stale.query(User).filter(User.username == "pharmacist").first()

            first = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.pharm)
            self.assertEqual(first.status_code, 200, first.text)

            with self.assertRaises(ApiError) as caught:
                held_service.resume(db=stale, held_id=held_id, user=user)
            self.assertEqual(caught.exception.status_code, 409,
                             "the second till was handed a cart the first till already took")
            self.assertEqual(caught.exception.code, "held_invoice_decided")
            stale.rollback()

            # and a discard on the same stale copy must not throw away a cart that was already sold
            with self.assertRaises(ApiError) as caught:
                held_service.discard(db=stale, held_id=held_id, reason="customer left", user=user)
            self.assertEqual(caught.exception.status_code, 409)
            stale.rollback()

            db = SessionLocal()
            try:
                audits = db.query(AuditLog).filter(AuditLog.action == "HELD_INVOICE_RESUMED",
                                                   AuditLog.entity_id == str(held_id)).count()
                self.assertEqual(audits, 1, "the same cart was resumed twice")
            finally:
                db.close()
        finally:
            stale.close()

    def test_expiry_never_relabels_a_cart_another_till_already_took(self):
        """The copy a request holds can be past its time while the row has already moved on. Expiring that copy
        must not overwrite the record of a cart that was resumed and may already be sold."""
        held_id = self.hold().json()["id"]
        stale = SessionLocal()
        try:
            row = stale.get(HeldInvoice, held_id)
            user = stale.query(User).filter(User.username == "pharmacist").first()
            first = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.pharm)
            self.assertEqual(first.status_code, 200, first.text)

            row.expires_at = clock.now() - timedelta(hours=1)  # this copy's own view: its time ran out
            with self.assertRaises(ApiError) as caught:
                held_service.discard(db=stale, held_id=held_id, reason="customer left", user=user)
            self.assertEqual(caught.exception.status_code, 409)
            stale.rollback()

            db = SessionLocal()
            try:
                self.assertEqual(db.get(HeldInvoice, held_id).status, "resumed",
                                 "a resumed cart was relabelled expired by another till's stale copy")
            finally:
                db.close()
        finally:
            stale.close()


if __name__ == "__main__":
    unittest.main()
