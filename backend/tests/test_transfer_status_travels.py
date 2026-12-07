"""A lot's state travels with it: a lot that expires while it is in transit does not land as sellable stock (#1790).

The transfer receive poured the shipped lot into the destination as `active` whatever state the source was in, so a
lot that expired between the ship date and the arrival date arrived on the destination's shelf looking sellable - an
expired medicine offered for sale at another branch, which is a patient-safety and licensing problem, not a
bookkeeping one. The pour now carries the lot's own state, and a lot whose expiry has passed at arrival lands
`expired`.
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import Branch  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class TransferStatusTravelsTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def test_a_lot_that_expires_in_transit_lands_expired(self):
        type(self).n += 1
        med = self.call("admin", "POST", "/api/medicines", {
            "name_en": f"Transit Exp {self.n}", "name_ar": f"ترانزيت {self.n}",
            "barcode": f"TRANSITEXP{self.n:04d}", "purchase_price": 10, "selling_price": 15}).json()["id"]
        expiry = (clock.today() + timedelta(days=2)).isoformat()
        r = self.call("admin", "POST", "/api/medicines/batches", {
            "medicine_id": med, "branch_id": self.branch_id, "batch_number": f"TRANSIT-EXP-{self.n}",
            "expiry_date": expiry, "quantity": 5, "purchase_price": 10})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            other = [b.id for b in db.query(Branch).order_by(Branch.id).all() if b.id != self.branch_id][0]
        finally:
            db.close()
        ship = self.call("admin", "POST", "/api/transfers/ship", {
            "from_branch_id": self.branch_id, "to_branch_id": other, "medicine_id": med, "quantity": 1})
        self.assertEqual(ship.status_code, 200, ship.text)
        later = datetime.combine(clock.today() + timedelta(days=10), datetime.min.time())
        with mock.patch("app.core.clock.now", return_value=later):
            rec = self.call("admin", "POST", f"/api/transfers/{ship.json()['id']}/receive", {})
        self.assertEqual(rec.status_code, 200, rec.text)
        db = SessionLocal()
        try:
            dest = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med,
                                                  MedicineBatch.branch_id == other).one()
            self.assertEqual(dest.quantity, 1)
            self.assertEqual(dest.status, "expired",
                             "a lot that expired on the way must not land as sellable stock")
        finally:
            db.close()


if __name__ == "__main__":
    import unittest
    unittest.main()
