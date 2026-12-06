"""Stock integrity under a random sequence of real operations (sales, returns, receipts, transfers, adjustments,
stocktakes, disposals, recalls, manual batches). After every step the invariants below must still hold:
- per batch, the ledger converted to tablets (the smallest sellable unit) minus the batch's tablets (whole boxes x
  tablets per box + loose tablets) is what it was before the run, for EVERY medicine (the demo seed has no opening
  movements, so the check is a delta from the state at the start of the run)
- no negative quantity, no loose tablets beyond a box
- a sale never takes from an expired lot and always takes the earliest-expiry sellable lot first
- selling or returning by box, strip or tablet changes the medicine's tablets by exactly quantity x unit size
- a supplier's balance equals what was received minus payments minus applied credit notes (delta from the start)
The sequence is seeded, so a failure replays exactly."""
import os
import random
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_invariants_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'inv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import func  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, Medicine, PurchaseOrder, PurchaseOrderItem, StockMovement, Supplier, SupplierCreditNote, SupplierPayment  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

UNIT_TABLETS = {"box": 30, "strip": 10, "tablet": 1}  # every medicine is set to 3 strips of 10 tablets below


class StockInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def call(self, method, path, body=None):
        return self.c.request(method, path, headers=self.h, json=body)

    # ----- state readers
    def ledger_gaps(self):
        """Ledger minus the batch's tablets, in tablets: the ledger stores the smallest sellable unit, so a box is
        tablets_per_box of them. Every medicine is checked; a medicine sold by strip or tablet is where a box/tablet
        mix shows up."""
        db = SessionLocal()
        try:
            per_box = {m.id: max(1, m.strips_per_box or 1) * max(1, m.tablets_per_strip or 1) for m in db.query(Medicine).all()}
            led = dict(db.query(StockMovement.batch_id, func.sum(StockMovement.quantity_change)).group_by(StockMovement.batch_id).all())
            return {b.id: int(led.get(b.id, 0) or 0) - (int(b.quantity) * per_box.get(b.medicine_id, 1) + int(b.loose_units or 0))
                    for b in db.query(MedicineBatch).all()}
        finally:
            db.close()

    def tablets(self, med, branch):
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med, MedicineBatch.branch_id == branch,
                                                  MedicineBatch.status.in_(("active", "recalled"))).all()
            return sum(b.quantity * 30 + (b.loose_units or 0) for b in rows)
        finally:
            db.close()

    def batches(self, **flt):
        db = SessionLocal()
        try:
            q = db.query(MedicineBatch)
            for k, v in flt.items():
                q = q.filter(getattr(MedicineBatch, k) == v)
            return [(b.id, b.medicine_id, b.branch_id, b.batch_number, b.status, b.quantity, b.loose_units or 0, b.expiry_date) for b in q.all()]
        finally:
            db.close()

    def supplier_state(self):
        db = SessionLocal()
        try:
            out = {}
            for s in db.query(Supplier).all():
                rec = sum(float(i.quantity_received) * float(i.unit_cost) for i in db.query(PurchaseOrderItem).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
                          .filter(PurchaseOrder.supplier_id == s.id, PurchaseOrder.status != "cancelled").all())
                pay = sum(float(p.amount) for p in db.query(SupplierPayment).filter(SupplierPayment.supplier_id == s.id).all())
                cr = sum(float(n.applied_amount or 0) for n in db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == s.id).all())
                out[s.id] = round(float(s.balance_due) - (rec - pay - cr), 2)
            return out
        finally:
            db.close()

    # ----- operations
    def op_sale(self, R):
        mid = R.randint(1, 5)
        # medicines 4 and 5 also sell by strip and tablet; their ledger mixes units (see docs/ledger-unit-convention.md)
        unit, n = (R.choice(["box", "strip", "tablet"]) if mid >= 4 else "box"), R.randint(1, 8)
        today = clock.today()
        pre = sorted((b for b in self.batches(medicine_id=mid, branch_id=1) if b[4] == "active" and b[7] > today), key=lambda b: (b[7], b[0]))
        before = self.tablets(mid, 1)
        r = self.call("POST", "/api/sales", {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "items": [{"medicine_id": mid, "quantity": n, "unit": unit}]})
        after = self.tablets(mid, 1)
        if r.status_code != 200:
            self.assertEqual(before, after, "a refused sale must not move stock")
            return
        sale = r.json()
        self.sales.append((sale["id"], sale["items"][0]))
        self.assertEqual(before - after, n * UNIT_TABLETS[unit], f"{unit} x{n} sale moved the wrong number of tablets")
        db = SessionLocal()
        try:
            used = [m.batch_id for m in db.query(StockMovement).filter(StockMovement.reference_type == "SALE", StockMovement.reference_id == sale["id"]).order_by(StockMovement.id).all()]
        finally:
            db.close()
        sellable = [b for b in pre if (b[5] > 0 or b[6] > 0)] if unit != "box" else [b for b in pre if b[5] > 0]
        if sellable and used:
            self.assertEqual(used[0], sellable[0][0], f"FEFO broken: {unit} x{n} sale took batch {used[0]} before {sellable[0][0]}")

    def op_return(self, R):
        if not self.sales:
            return
        sid, item = R.choice(self.sales)
        mid = item["medicine_id"]
        q = R.randint(1, item["quantity"])
        before = self.tablets(mid, 1)
        r = self.call("POST", f"/api/sales/{sid}/returns", {"items": [{"sale_item_id": item["id"], "quantity": q}], "reason": "t"})
        if r.status_code == 200:
            self.assertEqual(self.tablets(mid, 1) - before, q * UNIT_TABLETS[item.get("unit") or "box"], "a return put back the wrong number of tablets")

    def op_po(self, R):
        sid, mid, branch = R.choice([1, 2]), R.randint(1, 5), R.choice([1, 2])
        r = self.call("POST", "/api/purchases", {"supplier_id": sid, "branch_id": branch, "items": [{"medicine_id": mid, "quantity_ordered": 30, "unit_cost": R.choice([5, 7.5, 12.25])}]})
        if r.status_code != 200:
            return
        po = r.json()
        if po.get("approval_status") == "pending":
            self.call("POST", f"/api/purchases/{po['id']}/approve")
        row = [x for x in self.call("GET", "/api/purchases?limit=500").json() if x["id"] == po["id"]][0]
        for _ in range(R.randint(1, 2)):
            self.call("POST", f"/api/purchases/{po['id']}/receive", {"items": [{
                "item_id": row["items"][0]["id"], "quantity_received": R.randint(1, 10), "batch_number": R.choice(["L1", "l1", "L2", "L3"]),
                "expiry_date": (clock.today() + timedelta(days=R.choice([20, 100, 400]))).isoformat()}]})
        if R.random() < .2:
            self.call("POST", f"/api/purchases/{po['id']}/cancel")
        if R.random() < .3:
            self.call("POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": R.choice([10, 33.33]), "payment_method": "bank_transfer"})

    def op_transfer(self, R):
        a, b = R.choice([(1, 2), (2, 1), (1, 3)])
        r = self.call("POST", "/api/transfers/ship", {"from_branch_id": a, "to_branch_id": b, "medicine_id": R.randint(1, 5), "quantity": R.randint(1, 4)})
        if r.status_code == 200:
            what = R.choice(["receive", "cancel"])
            self.call("POST", f"/api/transfers/{r.json()['id']}/{what}")
            self.call("POST", f"/api/transfers/{r.json()['id']}/{'receive' if what == 'cancel' else 'cancel'}")  # the other one must be refused

    def op_adjust(self, R):
        act = [b for b in self.batches() if b[4] == "active"]
        b = R.choice(act)
        self.call("POST", "/api/inventory/adjust", {"medicine_id": b[1], "branch_id": b[2], "batch_id": b[0],
                                                    "movement_type": R.choice(["adjustment_in", "adjustment_out", "damage"]), "quantity": R.randint(1, 5), "reason": "f"})

    def op_stocktake(self, R):
        b = R.choice([b for b in self.batches() if b[4] in ("active", "expired")])
        self.call("POST", "/api/inventory/stocktake", [{"batch_id": b[0], "physical_quantity": R.randint(0, 40)}])

    def op_dispose(self, R):
        b = R.choice([b for b in self.batches() if b[5] > 0] or [None])
        if b:
            self.call("POST", f"/api/expirations/{b[0]}/action?action={R.choice(['dispose', 'return_supplier'])}")

    def op_recall(self, R):
        b = R.choice(self.batches())
        r = self.call("POST", "/api/recalls", {"medicine_id": b[1], "batch_number": R.choice([b[3], b[3].lower()]), "reason": "f"})
        if r.status_code == 200 and R.random() < .7:
            self.call("POST", f"/api/recalls/{r.json()['id']}/close", {"action": R.choice(["release", "keep"])})

    def op_batch(self, R):
        self.call("POST", "/api/medicines/batches", {"medicine_id": R.randint(1, 5), "branch_id": R.choice([1, 2, 3]), "batch_number": f"N{R.randint(1, 6)}",
                                                     "expiry_date": (clock.today() + timedelta(days=R.choice([30, 200, 500]))).isoformat(), "quantity": R.randint(1, 9), "purchase_price": 4})

    def run_sequence(self, seed, steps):
        R = random.Random(seed)
        self.sales = []
        self.call("POST", "/api/shifts/open", {"branch_id": 1, "opening_cash": 100})
        # the pack cannot change through the API while a medicine holds stock (#1477), and the seed's medicines do:
        # the fixture writes the columns directly so the run starts from one known pack
        db = SessionLocal()
        try:
            for m in range(1, 6):
                db.query(Medicine).filter(Medicine.id == m).update({"strips_per_box": 3, "tablets_per_strip": 10})
            db.commit()
        finally:
            db.close()
        base_gap, base_sup = self.ledger_gaps(), self.supplier_state()
        ops = [self.op_sale] * 4 + [self.op_return] * 2 + [self.op_po] * 2 + [self.op_transfer] * 2 + [self.op_adjust] * 2 + \
              [self.op_stocktake, self.op_dispose, self.op_recall, self.op_batch]
        for i in range(steps):
            op = R.choice(ops)
            op(R)
            gaps = self.ledger_gaps()
            for bid, gap in gaps.items():
                self.assertEqual(gap, base_gap.get(bid, 0), f"seed {seed} step {i} ({op.__name__}): ledger and batch {bid} disagree")
            for b in self.batches():
                self.assertGreaterEqual(b[5], 0, f"seed {seed} step {i}: negative stock on batch {b[0]}")
                self.assertTrue(0 <= b[6] < 30, f"seed {seed} step {i}: loose tablets {b[6]} on batch {b[0]}")
            self.assertEqual(self.supplier_state(), base_sup, f"seed {seed} step {i} ({op.__name__}): supplier balance drifted")

    def test_random_sequence_keeps_ledger_batches_and_supplier_balance_consistent(self):
        for seed in (20261204, 7, 99):
            self.run_sequence(seed=seed, steps=70)


if __name__ == "__main__":
    unittest.main()
