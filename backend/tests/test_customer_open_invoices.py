"""What is still open on each invoice, and how old the receivable is (#1723).

`debt_balance` is one number for the whole customer, and before this the only per-invoice figure anywhere was
`total - amount_paid` - which ignores the returns and the allocations that came off the same invoice. So the owner
could read a debt of 550.00 and had no way to say which invoice it belonged to, or how old it was.

Both answers come from `_open_invoices`, the same replay a payment is applied from. These tests pin that they agree
with the money: the open amount falls by exactly what was paid, the paid amount rises by it, and the aging buckets
carry the same total.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_openinv_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'oi.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerOpenInvoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            first = db.query(Branch).order_by(Branch.id).first()
            cls.b1 = first.id
            med = Medicine(name_en="OPEN-ITEM", name_ar="صنف مفتوح", barcode="OI-1", purchase_price=10,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            cls.med_id = med.id
            db.add(MedicineBatch(medicine_id=med.id, branch_id=cls.b1, batch_number="OI-B1", quantity=50,
                                 loose_units=0, initial_quantity=50, purchase_price=10,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "0"
            else:
                db.add(SystemSetting(key="tax_rate", value="0"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.b1, "opening_cash": 0}).status_code == 200
        cu = cls.c.post("/api/customers", headers=cls.h,
                        json={"name_en": "Open Invoice Customer", "phone": "01200008888", "address": "1 Nile Street"})
        assert cu.status_code == 200, cu.text
        cls.customer = cu.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        """Every test gets its own customer and its own 200.00 credit sale.

        The class shares one database and one seed, so state created by one test used to leak into the next: the first
        test made the invoices and the other three read them, which meant they failed when run alone or in any order
        other than the file's. A test that only passes in one order is a false certificate, not a passing test."""
        type(self)._n = getattr(type(self), "_n", 0) + 1
        cu = self.c.post("/api/customers", headers=self.h, json={
            "name_en": f"Open Invoice Customer {type(self)._n}",
            "phone": f"012000088{type(self)._n:02d}", "address": "1 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        self.customer = cu.json()["id"]
        self.sale = self._credit_sale(2)
        self.assertEqual(Decimal(str(self.sale["total_amount"])), Decimal("200.00"),
                         f"the fixture sale should be 200.00, got {self.sale['total_amount']}")

    def _credit_sale(self, qty):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": self.b1, "customer_id": self.customer, "payment_method": "credit",
            "amount_paid": 0, "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json().get("sale", r.json())

    def _pay(self, amount):
        r = self.c.post(f"/api/customers/{self.customer}/payments", headers=self.h,
                        json={"branch_id": self.b1, "amount": amount, "method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _open(self):
        r = self.c.get(f"/api/customers/{self.customer}/open-invoices", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_credit_sale_shows_as_an_open_invoice_with_its_own_total(self):
        sale = self.sale
        total = Decimal(str(sale["total_amount"]))
        body = self._open()
        row = next((i for i in body["invoices"] if i["invoice_number"] == sale["invoice_number"]), None)
        self.assertIsNotNone(row, f"the invoice {sale['invoice_number']} is not in the open list: {body}")
        self.assertEqual(Decimal(str(row["open"])), total, "a fresh credit sale is open for its whole total")
        self.assertEqual(Decimal(str(row["paid"])), Decimal("0.00"), "nothing has been paid on it")
        self.assertEqual(row["days_overdue"], 0, "sold today, so nothing is late")
        self.assertEqual(Decimal(str(body["aging"]["current"])), total,
                         "the whole receivable sits in the current bucket")

    def test_a_partial_payment_moves_the_open_amount_and_not_the_total(self):
        before = self._open()
        row_before = before["invoices"][0]
        open_before = Decimal(str(row_before["open"]))
        self._pay(50)
        after = self._open()
        row_after = next(i for i in after["invoices"] if i["sale_id"] == row_before["sale_id"])
        self.assertEqual(Decimal(str(row_after["open"])), open_before - Decimal("50.00"),
                         "the open amount falls by exactly what was paid")
        self.assertEqual(Decimal(str(row_after["paid"])), Decimal(str(row_before["paid"])) + Decimal("50.00"),
                         "and the paid amount rises by the same 50.00")
        self.assertEqual(Decimal(str(row_after["total"])), Decimal(str(row_before["total"])),
                         "the invoice total never moves")

    def test_the_statement_carries_the_same_per_invoice_answer(self):
        r = self.c.get(f"/api/customers/{self.customer}/statement", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertIn("open_invoices", data, "the statement has to answer 'which invoice is still open'")
        self.assertIn("aging", data)
        from_endpoint = {i["sale_id"]: i["open"] for i in self._open()["invoices"]}
        from_statement = {i["sale_id"]: i["open"] for i in data["open_invoices"]}
        self.assertEqual(from_statement, from_endpoint,
                         "one replay, two readers: the statement and the endpoint cannot disagree")

    def test_the_aging_report_totals_match_the_open_invoices(self):
        r = self.c.get("/api/customers/aging", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()["customers"]
        mine = next((e for e in rows if e["customer_id"] == self.customer), None)
        self.assertIsNotNone(mine, f"a customer who owes has to appear in the aging report: {rows}")
        open_total = sum(Decimal(str(i["open"])) for i in self._open()["invoices"])
        self.assertEqual(Decimal(str(mine["open_total"])), open_total)
        buckets = sum(Decimal(str(v)) for v in mine["buckets"].values())
        self.assertEqual(buckets, open_total, "the buckets have to add up to the open total")
        self.assertIn("current", mine["buckets"])


    def test_a_payment_larger_than_the_oldest_invoice_closes_it_and_carries_the_rest(self):
        """Oldest first is the rule the replay writes down; this is the case that used to break it.

        The fixture sale (200.00) is the oldest and a second sale of 400.00 follows it. A 350.00 payment has to close
        the oldest invoice completely and carry the remaining 150.00 to the newer one. The payment row was added and
        flushed before the replay ran, and the replay reads a payment with no allocations yet as unattributed money
        and takes it off the oldest invoice first - so the same 350.00 was subtracted twice, the older invoice came out
        at zero, and the whole allocation landed on the newer one. The customer had paid 350.00 and their oldest
        invoice still showed open in full.
        """
        older = self.sale
        newer = self._credit_sale(4)
        self.assertEqual(Decimal(str(newer["total_amount"])), Decimal("400.00"))
        paid = self._pay(350)

        body = self._open()
        rows = {i["sale_id"]: i for i in body["invoices"]}
        older_row = rows.get(older["id"])
        self.assertTrue(older_row is None or Decimal(str(older_row["open"])) == Decimal("0.00"),
                        f"a 350.00 payment closes the 200.00 oldest invoice: {older_row}")
        newer_row = rows.get(newer["id"])
        self.assertIsNotNone(newer_row, f"the newer invoice keeps the 150.00 that is left: {body}")
        self.assertEqual(Decimal(str(newer_row["open"])), Decimal("250.00"),
                         "400.00 less the 150.00 the older invoice did not need")
        self.assertEqual(Decimal(str(newer_row["paid"])), Decimal("150.00"))
        self.assertEqual(Decimal(str(body["total_open"])), Decimal("250.00"))
        self.assertEqual(Decimal(str(paid["debt_balance"])), Decimal("250.00"), "600.00 owed less 350.00 paid")
        buckets = sum(Decimal(str(v)) for v in body["aging"].values())
        self.assertEqual(buckets, Decimal("250.00"), "the buckets still add up to what is open")

    def test_a_payment_never_leaves_the_oldest_invoice_open_while_the_newest_takes_the_money(self):
        """The shape of the defect in one line: money went to the newest invoice and the oldest stayed untouched."""
        older = self.sale
        newer = self._credit_sale(4)
        self._pay(350)
        rows = {i["sale_id"]: i for i in self._open()["invoices"]}
        older_open = Decimal(str(rows.get(older["id"], {"open": 0})["open"]))
        newer_open = Decimal(str(rows.get(newer["id"], {"open": 0})["open"]))
        self.assertLess(older_open, newer_open,
                        f"the older invoice must be the one that got paid first, not the newer: "
                        f"older open {older_open}, newer open {newer_open}")


if __name__ == "__main__":
    unittest.main()
