"""A posted refund keeps the VAT it stored, whatever today's split rule says.

The refund split is a rule of the day the return is made. When the rule changes, a return that was already posted
must still read back its own share, its own VAT and its own net: the paper the customer holds says one number, and a
report printed months later has to print the same one. Recomputing a posted document with today's rule moves money
between 2100 and 4900 on days that are already closed.

Case: 100.00 taxable + 100.00 exempt, a 20.00 invoice discount, 14%. The bill is 192.60 with 12.60 of VAT, and a full
return of the taxable line gives back 102.60 = 90.00 net + 12.60 VAT. Under the old split (the bill spread by
net-before-discount + tax) the same line came out at 102.01, so 0.59 of turnover moved from the taxed pot to the
exempt one; that is #1939, and it is fixed. This test is about the next rule change: it patches the old split back in
and requires every reading of a posted return to stay where it was posted, because the share the customer paid for
the line is stored with the return line (`sale_return_items.paid_share`) instead of being re-derived on every read.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posted_refund_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posted.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.shared.values as values  # noqa: E402
from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleReturn, SystemSetting  # noqa: E402
from app.modules.finance.ledger import _sale_entries  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.values import refund_net_by_treatment, refund_tax  # noqa: E402

PIASTRE = Decimal("0.01")


def q2(value) -> Decimal:
    return Decimal(str(value)).quantize(PIASTRE)


def old_split_rule(sale):
    """The pre-#1939 split: the bill's total spread by net before the discount + tax."""
    items = list(getattr(sale, "items", None) or [])
    weights = {it.id: Decimal(str(it.line_total or 0)) + Decimal(str(it.tax_amount or 0)) for it in items}
    total = sum(weights.values(), Decimal("0"))
    amount = Decimal(str(sale.total_amount or 0))
    if total <= Decimal("0"):
        return {}
    return {line_id: amount * weight / total for line_id, weight in weights.items()}


class PostedRefundKeepsItsVatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.taxable = cls._medicine(db, "POSTED-TAX", "خاضع", "shop", "shop_default")
            cls.exempt = cls._medicine(db, "POSTED-EX", "معفى", "exempt", "vat_exempt_medicine")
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

    def _sell(self, items, discount):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": items, "payment_method": "cash",
            "amount_paid": 100000, "discount_amount": discount})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def _readings(self, sale_id):
        """Every number a posted refund is read by: the shared VAT function, the day book, and the treatment book."""
        db = SessionLocal()
        try:
            ret = db.query(SaleReturn).filter(SaleReturn.sale_id == sale_id).one()
            sale = db.query(Sale).filter(Sale.id == sale_id).one()
            items = {it.id: it for it in sale.items}
            lo = clock.now().replace(hour=0, minute=0, second=0, microsecond=0)
            legs = {}
            for entry in _sale_entries(db, lo, lo + timedelta(days=1), 1):
                if entry is None or entry["source"] != "refunds":
                    continue
                for account, debit, credit in entry["lines"]:
                    d, c = legs.get(account, (Decimal("0"), Decimal("0")))
                    legs[account] = (d + q2(debit), c + q2(credit))
            return {
                "stored_share": None if ret.items[0].paid_share is None else q2(ret.items[0].paid_share),
                "refund": q2(ret.refund_amount),
                "tax": q2(refund_tax(ret, sale, items)),
                "vat_2100": legs.get("2100", (Decimal("0"), Decimal("0")))[0],
                "turnover_4900": legs.get("4900", (Decimal("0"), Decimal("0")))[0],
                "shop_net": q2(refund_net_by_treatment(ret, sale, items)["shop"]),
            }
        finally:
            db.close()

    def test_a_rule_change_does_not_rewrite_a_posted_refund(self):
        sale = self._sell([{"medicine_id": self.taxable, "quantity": 1},
                           {"medicine_id": self.exempt, "quantity": 1}], discount=20)
        self.assertEqual(q2(sale["total_amount"]), Decimal("192.60"), sale)
        self.assertEqual(q2(sale["tax_amount"]), Decimal("12.60"), sale)
        line = next(it for it in sale["items"] if it["medicine_id"] == self.taxable)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": "posted-vat-1"},
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1}], "reason": "return"})
        self.assertEqual(200, r.status_code, r.text)

        posted = self._readings(sale["id"])
        self.assertEqual(posted["refund"], Decimal("102.60"), posted)
        self.assertEqual(posted["stored_share"], Decimal("102.60"),
                         f"what the customer paid for the line is stored with the return, not re-derived: {posted}")
        self.assertEqual(posted["tax"], Decimal("12.60"), posted)
        self.assertEqual(posted["vat_2100"], Decimal("12.60"), posted)
        self.assertEqual(posted["turnover_4900"], Decimal("90.00"), posted)
        self.assertEqual(posted["shop_net"], Decimal("90.00"), posted)

        with mock.patch.object(values, "paid_by_line", old_split_rule):
            moved = self._readings(sale["id"])
        self.assertEqual(moved, posted,
                         "a posted refund must read the same after the split rule changes; "
                         f"before the rule change {posted}, after {moved}")


if __name__ == "__main__":
    unittest.main()
