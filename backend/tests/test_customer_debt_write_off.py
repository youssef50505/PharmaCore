"""A debt the owner gives up on leaves a document, and the card, the statement and the books agree (issue #1484).

Before this, the only way to clear a balance was to hand-edit `debt_balance`: the card said 0.00, the statement said
the 100.00 was unexplained, 1100 still carried the receivable and the profit never carried the loss. Isolated
temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_writeoff_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'writeoff.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, CustomerWriteOff, Expense, PurchaseOrderItem, Sale, SaleItem, SaleReturn, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}


class CustomerDebtWriteOffTests(unittest.TestCase):
    """A quiet database: the seed's own sales, expenses and movements are wiped so the books show only this test."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            for model in (SaleItem, SaleReturn, Sale, Expense, StockMovement):
                db.query(model).delete()
            db.query(PurchaseOrderItem).delete()
            db.commit()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.c.post("/api/shifts/open", json={"branch_id": cls.branch, "opening_cash": 0}, headers=cls.h["admin"])

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def new_customer(self, name, phone):
        r = self.c.post("/api/customers", headers=self.h["admin"],
                        json={"name_en": name, "name_ar": name, "address": "1 Test Street", "phone": phone})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def credit_sale(self, customer_id, boxes=1):
        r = self.c.post("/api/sales", headers=self.h["admin"],
                        json={"branch_id": self.branch, "customer_id": customer_id, "payment_method": "credit",
                              "items": [{"medicine_id": 1, "quantity": boxes, "unit": "box"}], "amount_paid": 0})
        self.assertEqual(r.status_code, 200, r.text)
        return Decimal(str(r.json()["total_amount"]))

    def books(self):
        day = clock.today().isoformat()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h["admin"]).json()
        self.assertTrue(tb["balanced"])
        return {a["code"]: a for a in tb["accounts"]}

    def write_off(self, customer_id, amount, reason="customer left the country", role="admin"):
        return self.c.post(f"/api/customers/{customer_id}/write-off", headers=self.h[role],
                           json={"amount": amount, "reason": reason})

    def expenses_total(self):
        pnl = self.c.get(f"/api/reports/profit-loss?month={clock.today().strftime('%Y-%m')}", headers=self.h["admin"]).json()
        return Decimal(str(pnl["total_expenses"]))

    def test_a_written_off_debt_leaves_the_card_the_statement_and_the_books_agreeing(self):
        cid = self.new_customer("Gone Away", "01001110001")
        # the books are for today and other tests in this file also trade today, so every figure is a delta
        base_1100 = Decimal(str(self.books()["1100"]["balance"]))
        base_6110 = Decimal(str(self.books()["6110"]["debit"]))
        base_expenses = self.expenses_total()
        owed = self.credit_sale(cid)
        self.assertGreater(owed, Decimal("0"))
        self.assertEqual(Decimal(str(self.books()["1100"]["balance"])), base_1100 + owed)  # the receivable is on the books

        r = self.write_off(cid, float(owed))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(Decimal(str(r.json()["debt_balance"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(r.json()["amount"])), owed)

        st = self.c.get(f"/api/customers/{cid}/statement", headers=self.h["admin"]).json()
        self.assertEqual(Decimal(str(st["current_debt_balance"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(st["closing_balance"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(st["unreconciled"])), Decimal("0.00"))  # the write-off explains it
        self.assertTrue(any(line["type"] == "write_off" for line in st["lines"]))
        # the loss is in the profit and loss, once, on the day the owner gave up
        self.assertEqual(self.expenses_total(), base_expenses + owed)

        accounts = self.books()
        self.assertEqual(Decimal(str(accounts["1100"]["balance"])), base_1100)         # receivable gone
        self.assertEqual(Decimal(str(accounts["6110"]["debit"])), base_6110 + owed)    # bad debt, once
        self.assertEqual(Decimal(str(accounts["1010"]["debit"])), Decimal("0.00"))     # no money account touched

    def test_a_partial_write_off_leaves_the_rest_owing_and_still_explained(self):
        cid = self.new_customer("Half Gone", "01001110002")
        owed = self.credit_sale(cid)
        part = (owed / 2).quantize(Decimal("0.01"))
        r = self.write_off(cid, float(part))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(Decimal(str(r.json()["debt_balance"])), owed - part)
        st = self.c.get(f"/api/customers/{cid}/statement", headers=self.h["admin"]).json()
        self.assertEqual(Decimal(str(st["current_debt_balance"])), owed - part)
        self.assertEqual(Decimal(str(st["unreconciled"])), Decimal("0.00"))

    def test_the_refusals(self):
        cid = self.new_customer("Still Owes", "01001110003")
        owed = self.credit_sale(cid)
        over = self.write_off(cid, float(owed) + 100)
        self.assertEqual(over.status_code, 400, over.text)
        self.assertEqual(over.json()["code"], "write_off_exceeds_debt")
        self.assertIn(f"{owed:.2f}", over.json()["detail"])
        # a pharmacist is not the owner: giving up on money the pharmacy is owed is the owner's decision
        not_owner = self.write_off(cid, 1.0, role="pharmacist")
        self.assertEqual(not_owner.status_code, 403, not_owner.text)
        self.assertEqual(not_owner.json()["code"], "write_off_owner_only")
        # a reason is required, and it has to say something
        no_reason = self.c.post(f"/api/customers/{cid}/write-off", headers=self.h["admin"], json={"amount": 1.0, "reason": "x"})
        self.assertEqual(no_reason.status_code, 422, no_reason.text)
        # nothing above changed the card, the document list or the books
        base_1100 = Decimal(str(self.books()["1100"]["balance"]))
        with SessionLocal() as db:
            self.assertEqual(db.query(CustomerWriteOff).filter(CustomerWriteOff.customer_id == cid).count(), 0)
            self.assertEqual(Decimal(str(db.query(Customer).filter(Customer.id == cid).first().debt_balance)), owed)
        self.assertEqual(Decimal(str(self.books()["1100"]["balance"])), base_1100)

    def test_a_write_off_cannot_exceed_a_debt_that_is_already_gone(self):
        cid = self.new_customer("Settled", "01001110004")
        owed = self.credit_sale(cid)
        self.assertEqual(self.write_off(cid, float(owed)).status_code, 200)
        again = self.write_off(cid, 1.0)
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual(again.json()["code"], "write_off_exceeds_debt")

    def integrity(self):
        r = self.c.get("/api/admin/data-integrity", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return {row["key"]: row for row in r.json()["results"]}

    def test_a_balance_with_no_movement_behind_it_is_an_error_and_a_hand_edit_is_a_warning(self):
        """The scan that reported 39 checks and 0 findings on a database holding an unexplained debt (#1484)."""
        lost = self.new_customer("Lost Documents", "01001110005")
        self.credit_sale(lost)
        with SessionLocal() as db:  # the documents went away and the balance stayed, as a purged branch leaves it
            sale_ids = [r[0] for r in db.query(Sale.id).filter(Sale.customer_id == lost).all()]
            db.query(SaleItem).filter(SaleItem.sale_id.in_(sale_ids)).delete(synchronize_session=False)
            db.query(StockMovement).filter(StockMovement.reference_type == "SALE",
                                           StockMovement.reference_id.in_(sale_ids)).delete(synchronize_session=False)
            db.query(Sale).filter(Sale.id.in_(sale_ids)).delete(synchronize_session=False)
            db.commit()
        rows = self.integrity()
        self.assertIn(lost, rows["customers_balance_unexplained"]["sample_ids"])
        self.assertEqual(rows["customers_balance_unexplained"]["severity"], "error")
        self.assertNotIn(lost, rows["customers_balance_hand_edited"]["sample_ids"])

        edited = self.new_customer("Hand Edited", "01001110006")
        self.credit_sale(edited)
        # the state a hand edit used to leave behind cannot be created through the API any more: the update path
        # refuses the field, so the balance stays explained and no warning is raised. The scan still reports the
        # historic entries an older build wrote, which is why it is left in place.
        with SessionLocal() as db:
            owed = float(db.get(Customer, edited).debt_balance)
        r = self.c.put(f"/api/customers/{edited}", headers=self.h["admin"], json={"debt_balance": 0})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "debt_balance_readonly")
        with SessionLocal() as db:
            self.assertAlmostEqual(float(db.get(Customer, edited).debt_balance), owed, places=2)
        rows = self.integrity()
        self.assertNotIn(edited, rows["customers_balance_hand_edited"]["sample_ids"])
        self.assertNotIn(edited, rows["customers_balance_unexplained"]["sample_ids"])

    def test_a_written_off_debt_is_not_a_finding(self):
        cid = self.new_customer("Clean Write Off", "01001110007")
        owed = self.credit_sale(cid)
        self.assertEqual(self.write_off(cid, float(owed)).status_code, 200)
        rows = self.integrity()
        self.assertNotIn(cid, rows["customers_balance_unexplained"]["sample_ids"])
        self.assertNotIn(cid, rows["customers_balance_hand_edited"]["sample_ids"])


if __name__ == "__main__":
    unittest.main()
