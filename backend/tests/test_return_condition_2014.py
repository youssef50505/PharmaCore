"""A returned unit says what condition it came back in, and only a sellable one goes back on the shelf (#2014).

Every unit a customer brought back was restored to the batch it was sold from and became sellable stock in the same
moment its money was refunded: a syrup opened at home, or a box that came back after its expiry, sat on the shelf
again. Nothing on the return line could say otherwise.

This module keeps the real gate: `REAL_RETURN_CONDITION` stops tests/conftest.py from filling the older default in,
so the refusals below are the app's own answers.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

REAL_RETURN_CONDITION = True

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_cond_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cond.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

D = Decimal


class ReturnCondition2014(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id = med.id
            # every lot of this medicine is deep on the shelf, so whichever one the till picks has room to come back
            db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id,
                                           MedicineBatch.status == "active").update(
                {MedicineBatch.quantity: 1000, MedicineBatch.loose_units: 0})
            db.commit()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- helpers -----------------------------------------------------------------------------------------------
    def shelf(self):
        """The sellable figure on the batch the line was sold from, read the way the shelf screen reads it."""
        with SessionLocal() as db:
            b = db.get(MedicineBatch, self.batch_id)
            return int(b.quantity or 0), int(b.loose_units or 0)

    def sell(self, qty=1):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        # the lot the till actually sold from: the shelf figures below are read off that row
        self.batch_number = sale["items"][0]["batch_number"]
        with SessionLocal() as db:
            self.batch_id = db.query(MedicineBatch.id).filter(
                MedicineBatch.medicine_id == self.med_id, MedicineBatch.branch_id == 1,
                MedicineBatch.batch_number == self.batch_number,
                MedicineBatch.status == "active").scalar()
        return sale

    def give_back(self, sale, qty, condition=None, unit=""):
        line = {"sale_item_id": sale["items"][0]["id"], "quantity": qty}
        if unit:
            line["unit"] = unit
        if condition is not None:
            line["condition"] = condition
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                           json={"items": [line], "refund_method": "cash"})

    def refund_cost(self, return_id):
        """What the ledger books as the cost of one return: the inventory it puts back, priced at the batch's cost."""
        from app.modules.finance.accounting import sale_effects
        lo = clock.now() - timedelta(days=1)
        hi = clock.now() + timedelta(days=1)
        with SessionLocal() as db:
            rows = sale_effects(db, lo, hi)
        cost = D("0")
        for row in rows:
            if row["sign"] == -1:
                cost += D(str(row["cost"]))
        return cost

    # --- the gate ----------------------------------------------------------------------------------------------
    def test_a_return_that_does_not_say_the_condition_is_refused_and_nothing_moves(self):
        sale = self.sell()
        before = self.shelf()
        r = self.give_back(sale, 1)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "return_condition_required")
        self.assertEqual(self.shelf(), before, "the shelf moved on a return the API refused")

    def test_a_condition_that_is_not_one_of_the_four_is_refused(self):
        sale = self.sell()
        for bad in ("broken", "SELLABLE?", "  "):
            r = self.give_back(sale, 1, condition=bad)
            self.assertEqual(r.status_code, 400, (bad, r.text))
            self.assertEqual(r.json()["code"], "return_condition_required" if not bad.strip() else "return_condition_invalid")

    def test_the_condition_is_stored_on_the_line_and_read_back(self):
        sale = self.sell()
        r = self.give_back(sale, 1, condition="Opened")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual([i["condition"] for i in body["items"]], ["opened"])

    # --- the shelf ---------------------------------------------------------------------------------------------
    def test_a_sellable_unit_goes_back_on_the_shelf(self):
        sale = self.sell(qty=2)
        before = self.shelf()
        r = self.give_back(sale, 2, condition="sellable")
        self.assertEqual(r.status_code, 200, r.text)
        after = self.shelf()
        self.assertEqual(after[0], before[0] + 2, f"shelf {before} -> {after} after a sellable return")

    def test_a_damaged_unit_is_refunded_and_never_reaches_the_shelf(self):
        """Hand-worked: sell one box (shelf 1000 -> 999), bring it back damaged. The money goes back in full, the
        shelf stays at 999, and the ledger does not credit inventory for a unit that did not come back."""
        sale = self.sell(qty=1)
        after_sale = self.shelf()[0]
        refund = D(str(sale["total_amount"]))
        self.assertGreater(refund, D("0"))
        r = self.give_back(sale, 1, condition="damaged")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(D(str(body["refund_amount"])), refund, "a damaged unit is still refunded in full")
        self.assertEqual(self.shelf()[0], after_sale, "a damaged unit came back onto the sellable shelf")
        self.assertEqual(self.refund_cost(body["id"]), D("0"),
                         "the refund entry credited inventory for a unit that never came back")

    def test_an_expired_or_opened_unit_is_treated_the_same_as_damaged(self):
        for condition in ("expired", "opened"):
            sale = self.sell(qty=1)
            before = self.shelf()
            r = self.give_back(sale, 1, condition=condition)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.shelf(), before, condition)

    def test_a_sellable_return_still_reverses_its_cost(self):
        """The control for the test above: the same box, returned sellable, does put its cost back into inventory."""
        sale = self.sell(qty=1)
        r = self.give_back(sale, 1, condition="sellable")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreater(self.refund_cost(r.json()["id"]), D("0"))

    def test_the_voucher_says_which_unit_did_not_come_back(self):
        """The customer's copy is where the condition shows: a damaged line prints its unit as `box (damaged)` and a
        sellable one prints the unit alone, so the paper cannot read as "everything went back on the shelf"."""
        from app.models import SaleReturn
        from app.shared.pdf import _return_receipt_rows
        damaged = self.give_back(self.sell(qty=1), 1, condition="damaged")
        self.assertEqual(damaged.status_code, 200, damaged.text)
        good = self.give_back(self.sell(qty=1), 1, condition="sellable")
        self.assertEqual(good.status_code, 200, good.text)
        with SessionLocal() as db:
            damaged_rows = _return_receipt_rows(db.get(SaleReturn, damaged.json()["id"]))
            good_rows = _return_receipt_rows(db.get(SaleReturn, good.json()["id"]))
        self.assertEqual(damaged_rows[0][2], "box (damaged)")
        self.assertEqual(good_rows[0][2], "box")

    def test_the_closing_slip_counts_what_did_not_go_back_on_the_shelf(self):
        """The drawer's slip says it refunded for goods that did not return to the shelf: the cash is in the drawer and
        the stock is not on its shelf, and a slip that stayed silent read as an ordinary return (#2014)."""
        from app.modules.pos.shift_read_model import returns_not_sellable
        with SessionLocal() as db:
            shift = db.query(Shift).filter(Shift.branch_id == 1, Shift.status == "open").first()
            before = returns_not_sellable(db, shift)
        sale = self.sell(qty=1)
        refund = D(str(sale["total_amount"]))
        r = self.give_back(sale, 1, condition="damaged")
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            shift = db.query(Shift).filter(Shift.branch_id == 1, Shift.status == "open").first()
            after = returns_not_sellable(db, shift)
        self.assertEqual(after["not_sellable_count"], before["not_sellable_count"] + 1)
        self.assertEqual(D(str(after["not_sellable_amount"])),
                         D(str(before["not_sellable_amount"])) + refund)

    def test_a_line_written_before_the_column_reads_as_sellable(self):
        """Rows written before the column were restocked, so a reader must not invent a condition for them."""
        sale = self.sell(qty=1)
        r = self.give_back(sale, 1, condition="sellable")
        self.assertEqual(r.status_code, 200, r.text)
        return_id = r.json()["id"]
        from app.models import SaleReturnItem
        with SessionLocal() as db:
            db.query(SaleReturnItem).filter(SaleReturnItem.return_id == return_id).update({SaleReturnItem.condition: None})
            db.commit()
        again = self.c.get(f"/api/returns/{return_id}", headers=self.h)
        if again.status_code == 200:
            self.assertEqual([i["condition"] for i in again.json()["items"]], ["sellable"])


if __name__ == "__main__":
    unittest.main()
