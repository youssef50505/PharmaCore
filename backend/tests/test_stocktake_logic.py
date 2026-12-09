"""Classic stocktake logic and input guards: negative, decimal, empty and duplicate input, sales made while counting,
the stock ledger after apply, branch scope, history. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class StocktakeLogicTests(_Base):
    locals().update(_INHERITED)

    def make(self, tag, qty, branch=None, cost=1):
        db = SessionLocal()
        try:
            br = branch or db.query(Branch).order_by(Branch.id).first().id
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=cost, selling_price=cost * 2, min_stock=1)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=br, batch_number="L-" + tag, expiry_date=clock.today() + timedelta(days=100),
                              quantity=qty, initial_quantity=qty, purchase_price=cost, selling_price=cost * 2, status="active")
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

    def take(self, items, role="admin"):
        return self.call(role, "POST", "/api/inventory/stocktake", items)

    def test_bad_numbers_are_refused_and_stock_is_untouched(self):
        _, b = self.make("SK1", 40)
        for bad in (-5, 2.5, "abc", None, "٥ boxes"):
            r = self.take([{"batch_id": b, "physical_quantity": bad}])
            self.assertEqual(r.status_code, 422, (bad, r.status_code, r.text[:100]))
        self.assertEqual(self.qty(b), 40)
        # ٥ is not a bad number: it is a clerk counting on an Arabic keyboard, and it counts as five
        r = self.take([{"batch_id": b, "physical_quantity": "٥"}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.qty(b), 5)

    def test_empty_and_duplicate_lists_are_refused(self):
        _, b = self.make("SK2", 40)
        r = self.take([])
        self.assertEqual((r.status_code, r.json()["code"]), (400, "stocktake_empty"))
        r = self.take([{"batch_id": b, "physical_quantity": 10}, {"batch_id": b, "physical_quantity": 30}])
        self.assertEqual((r.status_code, r.json()["code"]), (400, "stocktake_duplicate_batch"))
        self.assertEqual(self.qty(b), 40)
        same = self.take([{"batch_id": b, "physical_quantity": 30}, {"batch_id": b, "physical_quantity": 30}])
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual((self.qty(b), same.json()["adjusted_count"]), (30, 1))

    def test_zero_is_a_real_count(self):
        _, b = self.make("SK3", 7)
        self.assertEqual(self.take([{"batch_id": b, "physical_quantity": 0}]).status_code, 200)
        self.assertEqual(self.qty(b), 0)

    def test_sales_while_counting_are_kept_when_the_screen_sends_what_it_showed(self):
        _, b = self.make("SK4", 40)  # screen showed 40, shelf has 38; 5 sold before the count was applied (system now 35)
        db = SessionLocal()
        try:
            db.get(MedicineBatch, b).quantity = 35
            db.commit()
        finally:
            db.close()
        r = self.take([{"batch_id": b, "physical_quantity": 38, "expected_quantity": 40}])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.qty(b), 33)  # 38 counted minus the 5 sold after the screen loaded, plus nothing else
        self.assertEqual(r.json()["results"][0]["variance"], -2)

    def test_without_expected_quantity_the_count_is_absolute_as_before(self):
        _, b = self.make("SK5", 40)
        self.assertEqual(self.take([{"batch_id": b, "physical_quantity": 38}]).status_code, 200)
        self.assertEqual(self.qty(b), 38)

    def test_ledger_and_history_show_the_applied_count(self):
        mid, b = self.make("SK6", 40)
        r = self.take([{"batch_id": b, "physical_quantity": 36}])
        self.assertEqual(r.status_code, 200)
        led = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}").json()["rows"][0]
        self.assertEqual((led["counted"], led["on_hand_now"]), (-4, 36))
        hist = self.call("admin", "GET", "/api/inventory/stocktakes").json()
        rows = hist if isinstance(hist, list) else hist.get("rows") or hist.get("items") or []
        self.assertIn(r.json()["session_id"], [x["id"] for x in rows])
        detail = self.call("admin", "GET", f"/api/inventory/stocktakes/{r.json()['session_id']}").json()
        line = detail["lines"][0]
        self.assertEqual((line["system_quantity"], line["counted_quantity"], line["variance"]), (40, 36, -4))

    def test_other_branch_batch_is_forbidden_for_branch_staff(self):
        db = SessionLocal()
        try:
            mine = db.query(User).filter(User.username == "pharmacist").first().branch_id
            other = [x.id for x in db.query(Branch).order_by(Branch.id).all() if x.id != mine][0]
        finally:
            db.close()
        _, b = self.make("SK7", 10, branch=other)
        r = self.take([{"batch_id": b, "physical_quantity": 1}], role="pharmacist")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.qty(b), 10)
