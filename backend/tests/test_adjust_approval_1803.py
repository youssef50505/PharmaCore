"""A write-off from the stock adjustment screen honours the same owner limits as a stock count (#1803).

The count screen held a large variance for the owner; the adjustment screen did not call the check at all, so a branch
pharmacist could zero a 3,000 lot with `adjustment_out` and book the loss alone. Same limits (500 EGP gross at cost,
10% of the system value), same gross reading, checked before anything leaves the shelf.
"""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Expense, StockMovement, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class AdjustApprovalTests(_Base):
    locals().update(_INHERITED)

    def setUp(self):
        super().setUp()
        db = SessionLocal()
        try:
            self.mine = db.query(User).filter(User.username == "pharmacist").first().branch_id
        finally:
            db.close()
        self.setting(500, 10)

    def setting(self, value, pct):
        r = self.call("admin", "PUT", "/api/settings",
                      {"settings": {"stocktake_approval_value": str(value), "stocktake_approval_pct": str(pct)}})
        self.assertEqual(r.status_code, 200, r.text)

    def med(self, tag, qty, cost):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=cost, selling_price=cost * 2, min_stock=1)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.mine, batch_number="L-" + tag,
                              expiry_date=clock.today() + timedelta(days=200), quantity=qty, initial_quantity=qty,
                              purchase_price=cost, selling_price=cost * 2, status="active")
            db.add(b)
            db.commit()
            return m.id, b.id
        finally:
            db.close()

    def qty(self, bid):
        db = SessionLocal()
        try:
            return db.get(MedicineBatch, bid).quantity
        finally:
            db.close()

    def adjust(self, role, mid, bid, movement, quantity):
        return self.call(role, "POST", "/api/inventory/adjust",
                         {"medicine_id": mid, "batch_id": bid, "branch_id": self.mine,
                          "movement_type": movement, "quantity": quantity, "reason": "count correction"})

    def test_a_pharmacist_cannot_zero_a_3000_lot_here(self):
        mid, bid = self.med("ADJ1803-BIG", 150, 20)  # 150 boxes at 20 = 3,000
        r = self.adjust("pharmacist", mid, bid, "adjustment_out", 150)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "adjustment_needs_approval",
                         f"the refusal has to name the reason: {r.text}")
        self.assertEqual(self.qty(bid), 150, "nothing leaves the shelf before the owner agrees")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(StockMovement).filter(StockMovement.batch_id == bid).count(), 0,
                             "no movement is written for a refused write-off")
        finally:
            db.close()

    def test_damage_over_the_limit_is_refused_before_it_books_the_loss(self):
        mid, bid = self.med("ADJ1803-DMG", 40, 25)  # 1,000
        r = self.adjust("pharmacist", mid, bid, "damage", 40)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.qty(bid), 40)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).filter(Expense.description.like(f"%{bid}%")).count(), 0,
                             "a refused damage write-off must not book a damage_loss expense")
        finally:
            db.close()

    def test_the_percent_limit_catches_what_the_value_limit_lets_through(self):
        mid, bid = self.med("ADJ1803-PCT", 100, 3)  # 300 on the shelf, 10% = 30
        r = self.adjust("pharmacist", mid, bid, "adjustment_out", 40)  # 120 at cost: under 500, over 10%
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.qty(bid), 100)

    def test_a_small_write_off_still_goes_through(self):
        mid, bid = self.med("ADJ1803-SMALL", 10, 3)  # 30 on the shelf; two boxes = 6
        r = self.adjust("pharmacist", mid, bid, "adjustment_out", 2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.qty(bid), 8)

    def test_the_owner_is_never_held_back(self):
        mid, bid = self.med("ADJ1803-OWNER", 150, 20)
        r = self.adjust("admin", mid, bid, "adjustment_out", 150)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.qty(bid), 0)

    def test_a_gain_that_covers_a_shortage_is_held_too(self):
        # the same limits, because a typed-in gain is how a 3,000 shortage stops looking like one: the money already left
        mid, bid = self.med("ADJ1803-GAIN", 150, 20)  # 3,000 on the shelf, add 30 boxes = 600 at cost
        r = self.adjust("pharmacist", mid, bid, "adjustment_in", 30)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "adjustment_needs_approval")
        self.assertIn("gain", r.json().get("detail", ""), f"a gain must not be called a write-off: {r.text}")
        self.assertEqual(self.qty(bid), 150, "nothing is added before the owner agrees")

    def test_a_small_gain_still_goes_through(self):
        mid, bid = self.med("ADJ1803-GAIN-SMALL", 10, 3)  # adding two boxes is 6
        r = self.adjust("pharmacist", mid, bid, "adjustment_in", 2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.qty(bid), 12)

    def test_an_arabic_screen_reads_the_refusal_in_arabic(self):
        mid, bid = self.med("ADJ1803-AR", 150, 20)
        r = self.c.post("/api/inventory/adjust",
                        json={"medicine_id": mid, "batch_id": bid, "branch_id": self.mine,
                              "movement_type": "adjustment_out", "quantity": 150, "reason": "count correction"},
                        headers={**self.h["pharmacist"], "Accept-Language": "ar"})
        self.assertEqual(r.status_code, 400, r.text)
        detail = r.json()["detail"]
        self.assertIn("الشطب", detail, f"the Arabic screen must not get the English sentence: {detail}")
        self.assertIn("3000.00", detail, "the sentence keeps the amount")

    def test_turning_the_limits_off_lets_the_screen_through(self):
        self.setting(0, 0)
        mid, bid = self.med("ADJ1803-OFF", 150, 20)
        r = self.adjust("pharmacist", mid, bid, "adjustment_out", 150)
        self.assertEqual(r.status_code, 200, r.text)
