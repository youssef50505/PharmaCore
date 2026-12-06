"""A lot left as loose tablets can be transferred to another branch, and the destination gets those tablets.

A transfer moved whole boxes only: the schema counted boxes, FEFO allocated boxes, and the pour added boxes at the
destination. A branch holding 25 loose tablets of an opened box had no way to send them, so the stock sat in a branch
that did not need it while the branch that did could not sell it. The transfer now takes its unit, the tablets come
out of the opened box first (breaking a whole box only when they run past it), and the destination receives them as
loose tablets of its own. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, clock  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 30  # 3 strips of 10


class TransferLooseTabletsTests(_Base):
    locals().update(_INHERITED)

    def setUp(self):
        type(self).n += 1
        self.tag = f"TL{type(self).n}"
        self.med = self.mk_med(self.tag)
        self.src = self.branch_id
        self.dst = self.mk_branch(self.tag)
        self.batch_id = self.mk_batch(self.med, self.src, self.tag + "-B1", boxes=1)
        self.call("cashier", "POST", "/api/shifts/open", {"opening_cash": 500})

    def mk_med(self, tag):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=30, selling_price=60, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.commit()
            return m.id
        finally:
            db.close()

    def mk_branch(self, tag):
        r = self.call("admin", "POST", "/api/branches",
                      {"name_en": f"Branch {tag}", "name_ar": f"فرع {tag}", "code": tag[-6:]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def mk_batch(self, med_id, branch_id, number, boxes=1, loose=0):
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=med_id, branch_id=branch_id, batch_number=number,
                              expiry_date=clock.today() + timedelta(days=300), quantity=boxes,
                              initial_quantity=boxes, loose_units=loose, purchase_price=30, selling_price=60,
                              status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def batch(self, batch_id):
        db = SessionLocal()
        try:
            b = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).one()
            return b.quantity, b.loose_units or 0
        finally:
            db.close()

    def dest_batch(self, number):
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch)
                 .filter(MedicineBatch.medicine_id == self.med, MedicineBatch.branch_id == self.dst,
                         MedicineBatch.batch_number == number).first())
            return None if b is None else (b.quantity, b.loose_units or 0)
        finally:
            db.close()

    def sell_tablets(self, qty):
        r = self.call("cashier", "POST", "/api/sales", {"branch_id": self.src, "payment_method": "cash",
                                                       "amount_paid": 200,
                                                       "items": [{"medicine_id": self.med, "quantity": qty,
                                                                  "unit": "tablet"}]})
        self.assertEqual(r.status_code, 200, r.text)

    def ship(self, quantity, unit=None):
        body = {"from_branch_id": self.src, "to_branch_id": self.dst, "medicine_id": self.med, "quantity": quantity}
        if unit:
            body["unit"] = unit
        return self.call("admin", "POST", "/api/transfers/ship", body)

    def test_01_loose_tablets_ship_and_arrive_as_loose_tablets(self):
        self.sell_tablets(5)  # the box opens: 0 boxes, 25 loose
        self.assertEqual(self.batch(self.batch_id), (0, PACK - 5))
        r = self.ship(PACK - 5, "tablet")
        self.assertEqual(r.status_code, 200, r.text)
        transfer_id = r.json()["id"]
        self.assertEqual(self.batch(self.batch_id), (0, 0))
        r = self.call("admin", "POST", f"/api/transfers/{transfer_id}/receive")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.dest_batch(self.tag + "-B1"), (0, PACK - 5))  # tablets stay tablets, never a sealed box
        db = SessionLocal()
        try:
            moves = (db.query(StockMovement)
                     .filter(StockMovement.medicine_id == self.med,
                             StockMovement.movement_type.in_(["transfer_out", "transfer_in"])).all())
            self.assertEqual(sorted(m.quantity_change for m in moves), [-(PACK - 5), PACK - 5])  # the ledger counts tablets
            self.assertTrue(all(m.units_per_box == PACK for m in moves))
        finally:
            db.close()

    def test_02_cancelling_mid_transit_puts_the_tablets_back(self):
        self.sell_tablets(5)
        r = self.ship(PACK - 5, "tablet")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("admin", "POST", f"/api/transfers/{r.json()['id']}/cancel")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.batch(self.batch_id), (0, PACK - 5))
        self.assertIsNone(self.dest_batch(self.tag + "-B1"))

    def test_03_tablets_break_a_whole_box_when_they_run_past_the_loose_stock(self):
        self.mk_batch(self.med, self.src, self.tag + "-B2", boxes=1)  # a second lot: 1 box
        self.sell_tablets(5)  # opens the first lot: that lot is 0 boxes + 25 loose
        # ask for 30 tablets: 25 loose from the first lot, then 5 out of the second lot's box
        r = self.ship(PACK, "tablet")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("admin", "POST", f"/api/transfers/{r.json()['id']}/receive")
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            dest = (db.query(MedicineBatch)
                    .filter(MedicineBatch.medicine_id == self.med, MedicineBatch.branch_id == self.dst).all())
            self.assertEqual(sum(b.quantity for b in dest), 0)
            self.assertEqual(sum((b.loose_units or 0) for b in dest), PACK)
        finally:
            db.close()

    def test_04_more_tablets_than_the_shelf_holds_is_refused(self):
        self.sell_tablets(5)  # 25 tablets in the lot
        r = self.ship(PACK, "tablet")
        self.assertEqual(r.status_code, 400, r.text)

    def sell_boxes(self, qty):
        r = self.call("cashier", "POST", "/api/sales", {"branch_id": self.src, "payment_method": "cash",
                                                       "amount_paid": 200,
                                                       "items": [{"medicine_id": self.med, "quantity": qty,
                                                                  "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)

    def test_06_a_returned_pack_seals_into_a_box_again_and_that_box_sells(self):
        """#1363: a box ships 5 tablets (lot reads 0 boxes + 25 loose), the cancel brings them back, and the lot has to
        read one sealed box again - not 0 boxes and 30 loose, which leaves a box on the shelf that no sale can take."""
        r = self.ship(5, "tablet")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.batch(self.batch_id), (0, PACK - 5))
        r = self.call("admin", "POST", f"/api/transfers/{r.json()['id']}/cancel")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.batch(self.batch_id), (1, 0))
        self.sell_boxes(1)  # the whole box sells; before the fix this is 400 'requested 1, available 0'
        self.assertEqual(self.batch(self.batch_id), (0, 0))

    def test_07_a_destination_lot_seals_into_a_box_when_the_received_tablets_fill_a_pack(self):
        """#1363 receive side: a lot holding 25 loose that receives 25 lands at 1 box + 20 loose, not 0 boxes + 50."""
        self.mk_batch(self.med, self.dst, self.tag + "-B1", boxes=0, loose=PACK - 5)
        r = self.ship(PACK - 5, "tablet")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("admin", "POST", f"/api/transfers/{r.json()['id']}/receive")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.dest_batch(self.tag + "-B1"), (1, PACK - 10))

    def test_05_whole_boxes_still_ship_as_before(self):
        r = self.ship(1)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("admin", "POST", f"/api/transfers/{r.json()['id']}/receive")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.dest_batch(self.tag + "-B1"), (1, 0))


if __name__ == "__main__":
    import unittest
    unittest.main()
