"""The write-off list is per customer (#1868): it shows that customer's rows and nobody else's.

`GET /api/customers/{id}/write-offs` was the one route in the app no test called. The debt a shop gives up is a loss
it booked; showing one customer's write-offs under another customer's name puts a stranger's loss on their statement.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_bad_debt_on_the_pl as _pl  # noqa: E402
from test_bad_debt_on_the_pl import SessionLocal  # noqa: E402
from app.models import Customer  # noqa: E402

_Base = _pl.BadDebtOnTheProfitAndLoss  # not bound by name, so pytest does not collect the base's tests twice
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class WriteOffListTests(_Base):
    locals().update(_INHERITED)

    def _write_off_something(self, customer_id):
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": customer_id, "payment_method": "credit",
            "items": [{"medicine_id": self.med, "quantity": 1}], "amount_paid": 0})
        self.assertEqual(sale.status_code, 200, sale.text)
        db = SessionLocal()
        try:
            owed = float(db.query(Customer).filter(Customer.id == customer_id).first().debt_balance or 0)
        finally:
            db.close()
        self.assertGreater(owed, 0, "the credit sale left nothing owed, so there is nothing to write off")
        w = self.c.post(f"/api/customers/{customer_id}/write-off", headers=self.h,
                        json={"amount": owed, "reason": "customer cannot pay"})
        self.assertEqual(w.status_code, 200, w.text)
        return owed

    def _second_customer(self):
        made = self.c.post("/api/customers", headers=self.h,
                           json={"name_en": "Other Debtor", "phone": "01000000188", "address": "Ismailia"})
        self.assertEqual(made.status_code, 200, made.text)
        return made.json()["id"]

    def test_the_list_shows_the_write_off_that_was_made(self):
        owed = self._write_off_something(self.cid)
        r = self.c.get(f"/api/customers/{self.cid}/write-offs", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()
        self.assertTrue(rows, "the write-off just made is not in the list")
        self.assertTrue(all(row["customer_id"] == self.cid for row in rows), rows)
        newest = rows[0]  # newest first
        self.assertEqual(round(float(newest["amount"]), 2), round(owed, 2))
        self.assertEqual(newest["reason"], "customer cannot pay")

    def test_another_customers_write_offs_do_not_appear(self):
        self._write_off_something(self.cid)
        other = self._second_customer()
        r = self.c.get(f"/api/customers/{other}/write-offs", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), [], "a customer who never had a debt written off sees an empty list")


del _Base  # the class above still holds it as its base; removing the name stops pytest collecting the base twice
