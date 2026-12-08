"""A refund must split a mixed bill the way the customer paid it, not the way the discount hides (#1939).

Case A: a 100.00 taxable line and a 100.00 exempt line on one bill with a 20.00 invoice discount. The bill's net is
180.00 (90.00 each after the discount), the VAT is 14% of the taxable 90.00 = 12.60, and the customer paid 192.60.

The refund spread that total over the lines by `line_total + tax_amount`: `line_total` is the net BEFORE the discount
while `tax_amount` is charged on the net AFTER it, so the weights summed to 212.60 against a 192.60 bill. Every line
took a share of a total smaller than its own weight, and the taxable line's 102.60 became 102.01 while the exempt
line's 90.00 became 90.59. The bill still added up, so nothing looked wrong: 0.59 of turnover moved from the taxed
pot to the exempt one on every such return, which is what the VAT return would have shown months later.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mixed_return_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mixed.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SystemSetting  # noqa: E402
from app.modules.finance.ledger import _sale_entries  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.values import line_net_after_discount, paid_by_line  # noqa: E402

PIASTRE = Decimal("0.01")


def q2(value) -> Decimal:
    return Decimal(str(value)).quantize(PIASTRE)


class MixedBillReturnSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.taxable = cls._medicine(db, "MIX-TAX", "خاضع", "shop", "shop_default")
            cls.exempt = cls._medicine(db, "MIX-EX", "معفى", "exempt", "vat_exempt_medicine")
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        cls.set_tax("14")

    @classmethod
    def _medicine(cls, db, barcode, name_ar, treatment, reason):
        med = Medicine(name_en=barcode, name_ar=name_ar, barcode=barcode, purchase_price=60.0, selling_price=100.0,
                       min_stock=0, tax_treatment=treatment, tax_reason_code=reason)
        db.add(med)
        db.flush()
        db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"B-{barcode}", quantity=50,
                             purchase_price=60.0, selling_price=100.0,
                             expiry_date=clock.today() + timedelta(days=300), status="active"))
        return med.id

    @classmethod
    def tearDownClass(cls):
        cls.set_tax("0")
        engine.dispose()

    @classmethod
    def set_tax(cls, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = str(rate)
            else:
                db.add(SystemSetting(key="tax_rate", value=str(rate)))
            db.commit()
        finally:
            db.close()

    def sell(self, items, discount):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": items, "payment_method": "cash",
            "amount_paid": 100000, "discount_amount": discount})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def split(self, sale_id):
        """{medicine_id: (net after the invoice discount, what the customer paid)} for one sale.

        Both maps are keyed by sale line id, so they are joined to the medicine here, inside one session: the line
        allocation needs the sale's items loaded."""
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.id == sale_id).one()
            nets = line_net_after_discount(row)
            paid = paid_by_line(row)
            return {it.medicine_id: (nets.get(it.id), paid.get(it.id)) for it in row.items}
        finally:
            db.close()

    def test_a_mixed_discounted_bill_gives_each_line_its_own_tax_back(self):
        """Case A, the whole point: 102.60 to the taxable line, 90.00 to the exempt one, 12.60 of VAT."""
        sale = self.sell([{"medicine_id": self.taxable, "quantity": 1},
                          {"medicine_id": self.exempt, "quantity": 1}], discount=20)
        self.assertEqual(q2(sale["total_amount"]), Decimal("192.60"), sale)
        self.assertEqual(q2(sale["tax_amount"]), Decimal("12.60"), sale)

        split = self.split(sale["id"])
        self.assertEqual({q2(net) for net, _paid in split.values()}, {Decimal("90.00")},
                         f"the discount splits 10.00 a line: {split}")
        self.assertEqual(q2(split[self.taxable][1]), Decimal("102.60"),
                         f"the taxable line paid 90.00 net + 12.60 VAT: {split}")
        self.assertEqual(q2(split[self.exempt][1]), Decimal("90.00"),
                         f"the exempt line paid its 90.00 net: {split}")
        self.assertEqual(sum((q2(paid) for _net, paid in split.values()), Decimal("0")), Decimal("192.60"),
                         "the shares must add up to the bill")

    def test_a_return_without_the_invoice_pays_the_same_102_60(self):
        """The invoice-less path prices the same line off the same sale, so it must land on the same figure."""
        sale = self.sell([{"medicine_id": self.taxable, "quantity": 1},
                          {"medicine_id": self.exempt, "quantity": 1}], discount=20)
        db = SessionLocal()
        try:
            batch = (db.query(MedicineBatch)
                     .filter(MedicineBatch.medicine_id == self.taxable, MedicineBatch.branch_id == 1,
                             MedicineBatch.status == "active").first().id)
        finally:
            db.close()
        r = self.c.post("/api/returns", headers=self.h, json={
            "items": [{"medicine_id": self.taxable, "quantity": 1, "batch_id": batch}],
            "refund_method": "cash", "reason": "customer came back without the invoice"})
        self.assertEqual(200, r.status_code, r.text)
        self.assertIsNone(r.json().get("sale_id"), r.text)
        self.assertEqual(q2(r.json()["items"][0]["amount"]), Decimal("102.60"),
                         f"the taxable line's share of the bill it came from: {r.json()}")

    def test_a_single_discounted_line_is_still_91_20(self):
        """A bill whose discount cannot be spread: nothing to redistribute, so the figure does not move."""
        sale = self.sell([{"medicine_id": self.taxable, "quantity": 1}], discount=20)
        self.assertEqual(q2(sale["total_amount"]), Decimal("91.20"), sale)
        split = self.split(sale["id"])
        self.assertEqual(q2(split[self.taxable][1]), Decimal("91.20"), split)

    def test_an_undiscounted_bill_is_still_114_00_and_100_00(self):
        sale = self.sell([{"medicine_id": self.taxable, "quantity": 1},
                          {"medicine_id": self.exempt, "quantity": 1}], discount=0)
        self.assertEqual(q2(sale["total_amount"]), Decimal("214.00"), sale)
        split = self.split(sale["id"])
        self.assertEqual(q2(split[self.taxable][1]), Decimal("114.00"), split)
        self.assertEqual(q2(split[self.exempt][1]), Decimal("100.00"), split)


    def test_the_day_book_books_the_money_the_customer_actually_got_back(self):
        """The other half of Case A: the refund reaches the ledger as 90.00 of turnover, 12.60 of VAT, 102.60 cash.

        The return split and the day book are two readings of one refund, so a split that is right on the screen and
        wrong in the book would still misstate the month. The turnover leg is the refund net of the VAT it carried,
        not the refund itself: 102.60 - 12.60 = 90.00, the net the taxable line paid after the discount.

        The day book aggregates every refund of the day into one entry per payment method, so this measures the
        difference the return made rather than the whole entry, which keeps it independent of the other cases here.
        """
        sale = self.sell([{"medicine_id": self.taxable, "quantity": 1},
                          {"medicine_id": self.exempt, "quantity": 1}], discount=20)
        line = next(it for it in sale["items"] if it["medicine_id"] == self.taxable)

        def refund_legs():
            """{account: (debit, credit)} summed over today's refunds entries."""
            lo = clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
            out = {}
            db = SessionLocal()
            try:
                entries = [e for e in _sale_entries(db, lo, lo + timedelta(days=1), 1)
                           if e is not None and e["source"] == "refunds"]
            finally:
                db.close()
            for entry in entries:
                for account, debit, credit in entry["lines"]:
                    d, c = out.get(account, (Decimal("0.00"), Decimal("0.00")))
                    out[account] = (d + q2(debit), c + q2(credit))
            return out

        before = refund_legs()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": "mix-ledger-1"},
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1}], "reason": "return"})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(q2(r.json()["refund_amount"]), Decimal("102.60"), r.text)
        after = refund_legs()

        def moved(account):
            d0, c0 = before.get(account, (Decimal("0.00"), Decimal("0.00")))
            d1, c1 = after.get(account, (Decimal("0.00"), Decimal("0.00")))
            return d1 - d0, c1 - c0

        self.assertEqual((Decimal("90.00"), Decimal("0.00")), moved("4900"),
                         f"turnover comes back net of the discount: 102.60 - 12.60; before {before}, after {after}")
        self.assertEqual((Decimal("12.60"), Decimal("0.00")), moved("2100"),
                         f"the VAT the taxable line carried; before {before}, after {after}")
        self.assertEqual((Decimal("0.00"), Decimal("102.60")), moved("1000"),
                         f"and the customer gets net + VAT; before {before}, after {after}")


if __name__ == "__main__":
    unittest.main()
