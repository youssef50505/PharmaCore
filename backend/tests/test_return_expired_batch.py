"""A return of an expired batch is a write-off, not sellable stock coming back.

Issue #1701: a sale made while a batch was live, returned after that batch expired, put the units straight back into
the batch. The batch stayed `active` with an expiry date in the past, the return put the box cost back into inventory
and reversed the cost of sale, and no screen said the stock could never be sold.

The receiving path already refuses this (`stock_service.py`: batch_not_active, "never pour stock into a disposed,
returned or expired batch"). The return path has to land on the same rule: the units come back from the customer, but
they do not become sellable stock again.

This file is the fail-before. It asserts the outcome the shop needs, not the shape of the fix:
- the expired batch does not grow into sellable stock again;
- the books keep the cost out of inventory (1200 delta stays at the sale's -cost) and put it in expenses (6900 +cost);
- the return itself still happens: the customer is refunded.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ret_exp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 're.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from sqlalchemy import func  # noqa: E402

from app.models import Branch, Medicine, MedicineBatch, StockMovement, Supplier  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BOX_COST = 40.0
BOX_PRICE = 100.0


class ReturnOfExpiredBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            br = db.query(Branch).order_by(Branch.id).first()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            med = Medicine(name_en="Exp Return Med", name_ar="دواء مرتجع منتهي", barcode="EXP-RET-1", category="x",
                           dosage_form="Tablet", purchase_price=BOX_COST, selling_price=BOX_PRICE, min_stock=1,
                           strips_per_box=3, tablets_per_strip=10, active_ingredient="x", strength="1mg")
            db.add(med)
            db.flush()
            early = MedicineBatch(medicine_id=med.id, branch_id=br.id, supplier_id=sup.id, batch_number="B-EARLY",
                                  expiry_date=clock.today() + timedelta(days=5), quantity=10, initial_quantity=10,
                                  purchase_price=BOX_COST, selling_price=BOX_PRICE, status="active")
            late = MedicineBatch(medicine_id=med.id, branch_id=br.id, supplier_id=sup.id, batch_number="B-LATE",
                                 expiry_date=clock.today() + timedelta(days=400), quantity=10, initial_quantity=10,
                                 purchase_price=BOX_COST, selling_price=BOX_PRICE, status="active")
            db.add_all([early, late])
            db.commit()
            cls.med_id, cls.branch_id, cls.early, cls.late = med.id, br.id, early.id, late.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login",
                                                        json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers -------------------------------------------------------------------------------------------------
    def _reset_shelf(self):
        """Every case starts from the same shelf: the module shares one database, and the case itself ages B-EARLY."""
        db = SessionLocal()
        try:
            for bid, exp in ((self.early, clock.today() + timedelta(days=5)),
                             (self.late, clock.today() + timedelta(days=400))):
                b = db.get(MedicineBatch, bid)
                b.expiry_date, b.quantity, b.loose_units, b.status = exp, 10, 0, "active"
            # the rows earlier cases returned into belong to the same shelf: empty them too
            db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id,
                                           MedicineBatch.id.notin_([self.early, self.late])).update(
                {"quantity": 0, "loose_units": 0}, synchronize_session=False)
            db.commit()
        finally:
            db.close()

    def _balances(self):
        """1200 and 6900 for the shop on the business day, read from the ledger the finance screens read."""
        db = SessionLocal()
        try:
            entries = journal(db, clock.today(), clock.today())
        finally:
            db.close()
        out = {"1200": 0.0, "6900": 0.0}
        for e in entries:
            for account, debit, credit in e["lines"]:
                if account in out:
                    out[account] += float(debit) - float(credit)
        return out

    def _sell_then_return(self):
        """One box sold while B-EARLY was live, then the batch ages past its expiry and the box comes back."""
        self._reset_shelf()
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": self.branch_id, "opening_cash": 0})
        self.assertIn(opened.status_code, (200, 201, 400), opened.text)  # 400: a shift from an earlier case is open
        before = self._balances()
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": self.branch_id, "payment_method": "cash", "amount_paid": BOX_PRICE,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        body = sale.json()
        line = body["items"][0]
        self.assertEqual(line.get("batch_number"), "B-EARLY", f"the sale must take the live early batch: {line}")
        sale_id, item_id = body["id"], line["id"]
        # time passes: the batch the box came from is now nine days past its expiry
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, self.early)
            b.expiry_date = clock.today() - timedelta(days=9)
            db.commit()
        finally:
            db.close()
        ret = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "expired batch return"})
        return ret, sale_id, before, self._balances()

    # -- the outcome the shop needs ------------------------------------------------------------------------------
    def test_the_customer_still_gets_the_money_back(self):
        ret, _sid, _b, _a = self._sell_then_return()
        self.assertEqual(ret.status_code, 200, ret.text)
        self.assertAlmostEqual(float(ret.json()["refund_amount"]), BOX_PRICE, places=2)

    def test_the_expired_batch_does_not_become_sellable_stock_again(self):
        ret, _sid, _b, _a = self._sell_then_return()
        self.assertEqual(ret.status_code, 200, ret.text)
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, self.early)
            self.assertFalse(b.quantity == 10 and b.status == "active",
                             f"a box went back into an expired batch as sellable stock: {b.batch_number} "
                             f"{b.quantity} boxes, status {b.status}, expiry {b.expiry_date}")
        finally:
            db.close()

    def test_the_books_keep_the_cost_out_of_inventory(self):
        """The box came back but can never be sold: it is an expense, not stock."""
        ret, _sid, before, after = self._sell_then_return()
        self.assertEqual(ret.status_code, 200, ret.text)
        inv = after["1200"] - before["1200"]
        exp = after["6900"] - before["6900"]
        self.assertAlmostEqual(inv, -BOX_COST, places=2,
                               msg=f"inventory must end where the sale left it (cost out, never back in): delta {inv}")
        self.assertAlmostEqual(exp, BOX_COST, places=2,
                               msg=f"the cost of an expired return belongs in expenses: 6900 delta {exp}")

    def test_the_returned_units_keep_their_lot_so_a_recall_still_finds_them(self):
        """A recall is per lot, not per row: a return that moved the units must not hide them from it."""
        opened = self.c.post("/api/recalls", headers=self.h,
                             json={"medicine_id": self.med_id, "batch_number": "B-EARLY", "reason": "defect"})
        self.assertEqual(opened.status_code, 200, opened.text)
        recall_id = opened.json()["id"]
        ret, _sid, _b, _a = self._sell_then_return()
        self.assertEqual(ret.status_code, 200, ret.text)
        db = SessionLocal()
        try:
            source = db.get(MedicineBatch, self.early)
            landed = (db.query(MedicineBatch)
                      .filter(MedicineBatch.medicine_id == self.med_id,
                              MedicineBatch.id != self.early,
                              func.lower(MedicineBatch.batch_number) == "b-early")
                      .order_by(MedicineBatch.id.desc()).first())
            self.assertIsNotNone(landed, "the returned units have no row of their own")
            self.assertEqual(landed.batch_number, source.batch_number, "the lot number must survive the return")
            self.assertEqual(landed.expiry_date, source.expiry_date, "the lot's expiry must survive the return")
            self.assertEqual(landed.status, "expired")
            self.assertEqual(landed.quantity, 1,
                             "the units sit in the expired lot, so the shelf shows them and the write-off values them at zero")
        finally:
            db.close()
        detail = self.c.get(f"/api/recalls/{recall_id}", headers=self.h)
        self.assertEqual(detail.status_code, 200, detail.text)
        rows = detail.json()["batches"]
        self.assertTrue(any(r["batch_status"] == "expired" and r["quantity_at_recall"] == 1 for r in rows),
                        f"the recall must list the row the units came back to: {rows}")

    def test_the_return_is_recorded_as_a_write_off_not_a_refund_of_stock(self):
        """Whoever reads the movements has to see the box did not go back on the shelf."""
        ret, _sid, _b, _a = self._sell_then_return()
        self.assertEqual(ret.status_code, 200, ret.text)
        db = SessionLocal()
        try:
            moves = db.query(StockMovement).filter(StockMovement.medicine_id == self.med_id).all()
            kinds = sorted({m.movement_type for m in moves})
            into_early = [m for m in moves if m.batch_id == self.early and m.quantity_change > 0]
        finally:
            db.close()
        self.assertEqual(into_early, [],
                         f"the expired batch must only carry the sale out, never a unit back in: movements {kinds}")


if __name__ == "__main__":
    unittest.main()
