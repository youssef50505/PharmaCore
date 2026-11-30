"""Pay-at-the-door cash is in the ledger as cash with the driver (1050) until he remits it; then it moves to Cash (1000).
A short collection is the customer's debt (1100). Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ledger_door_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ldoor.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import SessionLocal  # noqa: E402
from app.models import Sale  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
import test_delivery_cash as base  # noqa: E402


class LedgerDoorCashTests(base.DeliveryCashTests):
    def balances(self):
        db = SessionLocal()
        try:
            sale = db.query(Sale).order_by(Sale.id.desc()).first()
            day = sale.created_at.date()
            out = {}
            for e in journal(db, day, day, 1):
                for a, d, c in e["lines"]:
                    out[a] = out.get(a, 0) + float(d) - float(c)
            return out
        finally:
            db.close()

    def test_door_cash_is_not_ledger_cash_until_remitted(self):
        before = self.balances().get("1000", 0)
        sale = self.order()
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        self.post(sale_id, "deliver", collected_amount=total)
        after = self.balances()
        self.assertAlmostEqual(before, after.get("1000", 0), places=2)  # nothing reached the cash account
        self.assertAlmostEqual(total, after.get("1050", 0), places=2)  # it is with the driver
        self.assertEqual(200, self.post(sale_id, "remit", amount=total).status_code)
        done = self.balances()
        self.assertAlmostEqual(before + total, done.get("1000", 0), places=2)
        self.assertAlmostEqual(0.0, done.get("1050", 0), places=2)

    def test_a_short_collection_is_the_customers_debt_in_the_ledger(self):
        before = self.balances().get("1100", 0)
        sale = self.order(customer=True)
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.post(sale_id, "start")
        self.post(sale_id, "deliver", collected_amount=round(total - 10, 2))
        after = self.balances()
        self.assertAlmostEqual(10.0, after.get("1100", 0) - before, places=2)
        self.assertAlmostEqual(total - 10, after.get("1050", 0), places=2)

    def test_refunding_a_door_order_the_driver_never_collected_clears_cash_with_drivers(self):
        before = self.balances()
        sale = self.order()
        sale_id = sale.json()["id"]
        self.assertEqual(200, self.post(sale_id, "cancel").status_code)
        refund = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h["admin"])
        self.assertEqual(200, refund.status_code, refund.text)
        after = self.balances()
        self.assertAlmostEqual(before.get("1000", 0), after.get("1000", 0), places=2)  # no drawer money was ever involved
        self.assertAlmostEqual(before.get("1050", 0), after.get("1050", 0), places=2)


# the inherited delivery tests are not re-run here
for _name in [n for n in dir(base.DeliveryCashTests) if n.startswith("test_") and n not in LedgerDoorCashTests.__dict__]:
    setattr(LedgerDoorCashTests, _name, None)

if __name__ == "__main__":
    unittest.main()
