"""Deleting a branch must not leave a customer's or a supplier's balance with nothing behind it (issue #1449).

A balance lives on the party row, so the purge used to delete the invoices that explain a debt and leave the debt
standing: the customer still owed 400.00 and no screen could show what for. The purge is refused instead, naming the
party and pointing at their account.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_purgebalance_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'purgebalance.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, CustomerPayment, MedicineBatch, PurchaseOrder, PurchaseOrderItem, Sale, Shift, Supplier, SupplierCreditNote, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


_SEQ = [0]


def _next_id() -> int:
    """A counter, not `hash(name)`: Python randomises string hashing per process, so two names could share a number
    and the test would fail for a reason nobody can reproduce (#2586)."""
    _SEQ[0] += 1
    return _SEQ[0]



class BranchPurgePartyBalanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h)

    def make_branch(self, code):
        r = self.call("POST", "/api/branches", {"name_en": "Purge " + code, "name_ar": "فرع " + code, "code": code})
        self.assertEqual(r.status_code, 200, r.text)
        bid = r.json()["id"]
        with SessionLocal() as db:
            main = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
            batch = (db.query(MedicineBatch)
                     .filter(MedicineBatch.branch_id == main.id, MedicineBatch.status == "active",
                             MedicineBatch.quantity > 20, MedicineBatch.expiry_date > clock.today()).first())
            med_id, main_id = batch.medicine_id, main.id
            admin_id = db.query(User).filter(User.username == "admin").first().id
            db.add(Shift(branch_id=bid, opened_by=admin_id, opening_cash=0, status="open"))
            db.commit()
        r = self.call("POST", "/api/branches/transfers",
                      {"from_branch_id": main_id, "to_branch_id": bid, "medicine_id": med_id, "quantity": 10})
        self.assertEqual(r.status_code, 200, r.text)
        return bid, med_id

    def debt(self, customer_id):
        with SessionLocal() as db:
            return Decimal(str(db.query(Customer).filter(Customer.id == customer_id).first().debt_balance))

    def new_customer(self, name):
        r = self.call("POST", "/api/customers", {"name_en": name, "name_ar": name, "address": "1 Test Street", "phone": "0100" + str(_next_id()).zfill(7)})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_a_purge_that_would_strand_a_customer_balance_is_refused_and_changes_nothing(self):
        """#1449 exactly: a credit sale and a payment in the branch, then delete it. The 400.00 debt must keep its invoice."""
        bid, med_id = self.make_branch("PB1")
        cid = 2  # the seeded customer with debt on the card
        before = self.debt(cid)
        sale = self.call("POST", "/api/sales", {"branch_id": bid, "customer_id": cid, "payment_method": "credit",
                                                "items": [{"medicine_id": med_id, "quantity": 2, "unit": "box"}],
                                                "amount_paid": 0})
        self.assertEqual(sale.status_code, 200, sale.text)
        owed = Decimal(str(sale.json()["total_amount"]))
        self.assertEqual(self.debt(cid), before + owed)  # the credit sale is the only thing that moved the debt
        paid = self.call("POST", f"/api/customers/{cid}/payments", {"branch_id": bid, "amount": 10, "method": "cash"})
        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(self.debt(cid), before + owed - Decimal("10"))

        name = "Purge PB1"
        r = self.call("DELETE", f"/api/branches/{bid}?confirm={quote(name)}")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "branch_has_party_balance")
        detail = r.json()["detail"]
        self.assertIn("عميل", detail)  # it names the party
        self.assertIn(f"{self.debt(cid):.2f}", detail)  # and the balance to settle
        self.assertIn("كشف حساب", detail)  # and where to go

        with SessionLocal() as db:  # nothing was deleted and the debt still has its invoice
            self.assertEqual(db.query(Sale).filter(Sale.branch_id == bid).count(), 1)
            self.assertEqual(db.query(CustomerPayment).filter(CustomerPayment.branch_id == bid).count(), 1)
            self.assertFalse(db.query(Branch).filter(Branch.id == bid).first().code.startswith("~deleted~"))
        self.assertEqual(self.debt(cid), before + owed - Decimal("10"))

    def test_a_purge_proceeds_once_the_party_owes_nothing_at_that_branch(self):
        """A settled customer does not block the purge: the movements the purge removes already add up to zero."""
        bid, med_id = self.make_branch("PB2")
        cid = self.new_customer("Settled Customer")
        sale = self.call("POST", "/api/sales", {"branch_id": bid, "customer_id": cid, "payment_method": "credit",
                                                "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
                                                "amount_paid": 0})
        self.assertEqual(sale.status_code, 200, sale.text)
        owed = Decimal(str(sale.json()["total_amount"]))
        paid = self.call("POST", f"/api/customers/{cid}/payments", {"branch_id": bid, "amount": float(owed), "method": "cash"})
        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(self.debt(cid), Decimal("0.00"))

        r = self.call("DELETE", f"/api/branches/{bid}?confirm={quote('Purge PB2')}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["deleted"])
        with SessionLocal() as db:
            self.assertEqual(db.query(Sale).filter(Sale.branch_id == bid).count(), 0)

    def mk_supplier(self, name):
        r = self.call("POST", "/api/suppliers", {"name_en": name, "name_ar": name})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def receive_into_branch(self, bid, med_id, qty=10, cost=25.0):
        """A purchase order received at the branch: it raises the supplier's balance_due and its batch sits there."""
        sid = self.mk_supplier(f"Purge Supplier {bid}")
        r = self.call("POST", "/api/purchases", {"supplier_id": sid, "branch_id": bid,
                                                 "items": [{"medicine_id": med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        with SessionLocal() as db:
            item_id = db.query(PurchaseOrderItem.id).filter(PurchaseOrderItem.purchase_order_id == po_id).first()[0]
        expiry = (clock.today().replace(year=clock.today().year + 1)).isoformat()
        r = self.call("POST", f"/api/purchases/{po_id}/receive",
                      {"items": [{"item_id": item_id, "quantity_received": qty, "batch_number": f"PB{bid}", "expiry_date": expiry}]})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            batch_id = db.query(MedicineBatch).filter(MedicineBatch.batch_number == f"PB{bid}").first().id
            balance = Decimal(str(db.query(Supplier).filter(Supplier.id == sid).first().balance_due))
        return sid, batch_id, balance

    def test_a_purge_that_would_strand_a_supplier_balance_is_refused(self):
        """A received order is what explains balance_due, and the purge takes it: 250.00 would stay owing with no order."""
        bid, med_id = self.make_branch("PB3")
        sid, _batch_id, balance = self.receive_into_branch(bid, med_id)
        self.assertEqual(balance, Decimal("250.00"))  # 10 boxes at 25.00, hand arithmetic, nothing else on the card

        r = self.call("DELETE", f"/api/branches/{bid}?confirm={quote('Purge PB3')}")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "branch_has_party_balance")
        self.assertIn("مورد", r.json()["detail"])
        self.assertIn("250.00", r.json()["detail"])
        with SessionLocal() as db:
            self.assertEqual(db.query(PurchaseOrder).filter(PurchaseOrder.branch_id == bid).count(), 1)
            self.assertEqual(Decimal(str(db.query(Supplier).filter(Supplier.id == sid).first().balance_due)), Decimal("250.00"))

    def test_a_return_to_the_supplier_at_the_branch_blocks_it_too(self):
        """The credit note hangs off the batch that the purge deletes, so the credit it applied goes with it."""
        bid, med_id = self.make_branch("PB4")
        sid, batch_id, _balance = self.receive_into_branch(bid, med_id)
        r = self.call("POST", f"/api/suppliers/{sid}/returns",
                      {"batch_id": batch_id, "quantity": 2, "unit": "box", "reason": "damaged"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(Decimal(str(r.json()["applied_to_balance"])), Decimal("50.00"))  # 2 x 25.00 off what we owe
        self.assertEqual(Decimal(str(r.json()["new_balance_due"])), Decimal("200.00"))
        with SessionLocal() as db:  # the note lives on the branch's batch
            note = db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == sid).first()
            self.assertEqual(note.batch_id, batch_id)

        r = self.call("DELETE", f"/api/branches/{bid}?confirm={quote('Purge PB4')}")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "branch_has_party_balance")
        self.assertIn("مورد", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
