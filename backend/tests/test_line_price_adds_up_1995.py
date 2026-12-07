"""The price stored on a sale line is the price the till charged for that unit (#1995).

A tablet of a 46.00 box of 24 is rung at 1.92: `money_round(46.00 / 24)` is what the drawer takes, and 24 tablets are
46.08. The line used to store the raw share, 1.9167, so `unit_price x quantity` said 46.00 while the customer paid
46.08 - the same number computed in two places, rounded in one of them.

The rule this protects: on every sale line, `unit_price x quantity - discount_amount` is `line_total` to the piaster,
and `sold_unit_price x sold_quantity` is `line_total` to the piaster. The paper, the exports and the e-invoice all read
one of those two, so a line that does not multiply out is a number a report can disagree with the drawer about.

main agent decision 10:27 (#1995, and the paper half is #1903).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lineprice_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lineprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PIASTER = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(PIASTER, rounding=ROUND_HALF_UP)


class TheLinePriceAddsUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # 2 strips of 12 tablets in a box at 46.00: a tablet is 1.91666..., rung at 1.92
            med = Medicine(name_en="Antinal", name_ar="أنتينال", barcode="LINE-PRICE-1",
                           strips_per_box=2, tablets_per_strip=12, purchase_price=30, selling_price=46.00)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="LP-1", quantity=20, loose_units=0,
                                 purchase_price=30, selling_price=46.00,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.med_id = med.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 200}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, unit, quantity, discount=0):
        item = {"medicine_id": self.med_id, "quantity": quantity, "unit": unit}
        if discount:
            item["discount_amount"] = discount
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 200, "items": [item]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def lines(self, sale_id):
        with SessionLocal() as db:
            return db.query(SaleItem).filter(SaleItem.sale_id == sale_id).all()

    def assert_line_adds_up(self, sale_id, expected_total):
        """Both readings of one line agree with each other and with the drawer, to the piaster."""
        lines = self.lines(sale_id)
        by_unit = Decimal("0")
        by_sold_unit = Decimal("0")
        for line in lines:
            charged = money(Decimal(str(line.unit_price)) * Decimal(str(line.quantity))
                            - Decimal(str(line.discount_amount or 0)))
            self.assertEqual(charged, money(line.line_total),
                             f"unit_price {line.unit_price} x {line.quantity} - {line.discount_amount} "
                             f"!= line_total {line.line_total} on sale item {line.id}")
            by_unit += charged
            sold_price = Decimal(str(line.sold_unit_price or 0))
            sold_qty = Decimal(str(line.sold_quantity or 0))
            if sold_price and sold_qty:
                # the sold unit reads the same line: the price of the unit rung, times how many, less the discount
                net = money(sold_price * sold_qty - Decimal(str(line.discount_amount or 0)))
                self.assertEqual(net, money(line.line_total),
                                 f"sold_unit_price {sold_price} x {sold_qty} less discount != line_total {line.line_total}")
                by_sold_unit += net
        self.assertEqual(by_unit, money(expected_total))
        if by_sold_unit:
            self.assertEqual(by_sold_unit, money(expected_total))

    def test_24_tablets_rung_at_1_92_add_up_to_46_08(self):
        # the case in the issue: the drawer takes 46.08, and the stored price has to say so
        self.assert_line_adds_up(self.sell("tablet", 24), Decimal("46.08"))

    def test_7_tablets_rung_at_1_92_add_up_to_13_44(self):
        self.assert_line_adds_up(self.sell("tablet", 7), Decimal("13.44"))

    def test_2_strips_add_up_to_46_00(self):
        # rung per strip at 23.00: the strip is the sold unit, and the tablet share is the exact one
        self.assert_line_adds_up(self.sell("strip", 2), Decimal("46.00"))

    def test_1_box_is_untouched(self):
        self.assert_line_adds_up(self.sell("box", 1), Decimal("46.00"))

    def test_a_discounted_tablet_line_still_adds_up(self):
        # the discount is its own field: the price stays the rung 1.92 and the line nets 36.08
        self.assert_line_adds_up(self.sell("tablet", 24, discount=10), Decimal("36.08"))


if __name__ == "__main__":
    unittest.main()
