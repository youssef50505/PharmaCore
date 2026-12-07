"""The demo's shop tax rate is 14, and every VAT reading in the register was taken at 14.

A demo that seeds `tax_rate = 0` turns every VAT measurement into a false zero: a `shop`-treated line is taxed at 0.00
because the rate is zero, not because the treatment was lost, and a returned unit gives back the net and reads like a
withheld tax. Measured on `c3b9b564` before the rate was fixed: a taxable unit sold for 68.00 recorded `tax_amount 0.00`
and `change_amount 9.52` on a 77.52 payment - a zero that says nothing about the code under test.

The rate is a decision, not an accident (14, owner, 2026-12-07), so a test pins it: without one the number can go back
to zero and no other reading in the suite would show it.
"""
import unittest

from app.core.database import Base, SessionLocal, engine
from app.models.system_audit import SystemSetting
from app.modules.platform.seed import DEMO_TAX_RATE, seed_database


class SeedWritesTheShopTaxRate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").one()
            cls.rate = row.value
        finally:
            db.close()

    def test_the_demo_shop_tax_rate_is_14(self):
        self.assertEqual("14", self.rate,
                         "the demo seeds a shop tax rate of 14; at 0 every VAT reading in the suite is a false zero")

    def test_the_rate_the_seed_writes_is_the_rate_its_sale_lines_use(self):
        self.assertEqual(14.0, DEMO_TAX_RATE,
                         "the settings row and the seeded sale lines have to agree on one rate, or the book and the "
                         "lines disagree on the same month")


if __name__ == "__main__":
    unittest.main()
