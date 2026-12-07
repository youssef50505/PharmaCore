"""A fresh shop's VAT book says which of its sales were taxable.

The seeded catalogue is 20 exempt medicines and one taxable cosmetic, and the seeded history sells only medicines. So
the month's `taxable_sales` for a shop nobody has rung yet is zero, and `exempt_sales` carries the demo turnover. When
the demo lines were written with no treatment, the book could not tell them from a taxable sale nobody taxed: it
reported 15,756.70 of taxable sales against 0.00 collected, which is a wrong line on a return rather than a missing
one. The book reads the lines; the seed has to write them.
"""
import unittest

from fastapi.testclient import TestClient

from app.core import clock
from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models import Medicine
from app.modules.platform.seed import seed_database


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class SeededVatBookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.shop_id = (db.query(Medicine).filter(Medicine.tax_treatment == "shop").first()).id
            cls.exempt_id = (db.query(Medicine).filter(Medicine.tax_treatment == "exempt").first()).id
            cls.shop_price = float(db.get(Medicine, cls.shop_id).selling_price)
            cls.exempt_price = float(db.get(Medicine, cls.exempt_id).selling_price)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text
        cls.month = clock.today().strftime("%Y-%m")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def book(self):
        r = self.c.get(f"/api/reports/vat?month={self.month}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sell(self, items):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # The name carries a number on purpose: unittest runs these alphabetically, and this one measures the seeded
    # history before any other test in the class rings a taxable item.
    def test_00_the_seeded_history_is_exempt_turnover_not_taxable(self):
        before = self.book()
        self.assertEqual(float(before["taxable_sales"]), 0.0,
                         f"the demo sells only exempt medicines, so nothing is taxable: {before['days'][:2]}")
        self.assertGreater(float(before["exempt_sales"]), 0.0, before)
        self.assertEqual(float(before["tax_collected"]), 0.0, before)

    def test_a_taxable_sale_lands_in_the_taxable_part_with_its_tax(self):
        before = self.book()
        sale = self.sell([{"medicine_id": self.shop_id, "quantity": 1}])
        after = self.book()
        moved = float(after["taxable_sales"]) - float(before["taxable_sales"])
        self.assertAlmostEqual(moved, self.shop_price, places=2, msg=(sale, before["taxable_sales"], after["taxable_sales"]))
        self.assertAlmostEqual(float(after["tax_collected"]) - float(before["tax_collected"]),
                               round(self.shop_price * 0.14, 2), places=2, msg=after)

    def test_a_mixed_bill_puts_only_its_taxable_line_in_the_taxable_part(self):
        before = self.book()
        sale = self.sell([{"medicine_id": self.exempt_id, "quantity": 1},
                          {"medicine_id": self.shop_id, "quantity": 1}])
        after = self.book()
        moved = float(after["taxable_sales"]) - float(before["taxable_sales"])
        self.assertAlmostEqual(moved, self.shop_price, places=2, msg=(sale, moved))
        self.assertAlmostEqual(float(sale["tax_amount"]), round(self.shop_price * 0.14, 2), places=2, msg=sale)
        moved_exempt = float(after["exempt_sales"]) - float(before["exempt_sales"])
        self.assertAlmostEqual(moved_exempt, self.exempt_price, places=2, msg=(sale, moved_exempt))


if __name__ == "__main__":
    unittest.main()
