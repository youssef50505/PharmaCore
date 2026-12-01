"""Randomized stock reconciliation: after a random walk of receives, box/strip/tablet sales, full
refunds, transfers (received and cancelled) and disposals across two branches, the sellable tablets
on the shelves (sum of quantity * tablets_per_box + loose_units over active batches) must equal the
tablets the operation log says each (branch, medicine) holds. Catches stock that leaks, doubles or
changes hands silently - the same style of reconciliation area 4 runs for money. Deterministic seed.
Isolated temporary SQLite database."""
import os
import random
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stockrecon_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'recon.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()
FORMS = [(1, 10), (2, 10), (3, 4), (1, 1)]  # (strips_per_box, tablets_per_strip); tpb 10, 20, 12, 1


class StockReconciliationRandomized(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branches = [b.id for b in db.query(Branch).order_by(Branch.id).all()][:2]
            assert len(cls.branches) == 2
            sup = Supplier(name_en="Recon Supplier", name_ar="مورد", is_active=True)
            db.add(sup)
            db.flush()
            cls.supplier = sup.id
            cls.meds = {}
            for i, (spb, tps) in enumerate(FORMS):
                m = Medicine(name_en=f"Recon Med {i}", name_ar=f"دواء {i}", barcode=f"RECON{i}",
                             purchase_price=10, selling_price=20, min_stock=0,
                             strips_per_box=spb, tablets_per_strip=tps)
                db.add(m)
                db.flush()
                cls.meds[m.id] = max(1, spb) * max(1, tps)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # a shift is opened by someone of that branch: admin covers branch 1, the Maadi pharmacist branch 2
        r2 = cls.c.post("/api/auth/login", json={"username": "inventory", "password": "inv123"})
        hb = [cls.h, {"Authorization": f"Bearer {r2.json()['access_token']}"}]
        for b, hh in zip(cls.branches, hb):
            assert cls.c.post("/api/shifts/open", headers=hh, json={"branch_id": b, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _receive(self, med, branch, qty, tag):
        po = self.c.post("/api/purchases", headers=self.h, json={
            "supplier_id": self.supplier, "branch_id": branch,
            "items": [{"medicine_id": med, "quantity_ordered": qty, "unit_cost": 10}]})
        self.assertEqual(po.status_code, 200, po.text)
        item = next(p for p in self.c.get("/api/purchases?limit=200", headers=self.h).json()
                    if p["id"] == po.json()["id"])["items"][0]
        r = self.c.post(f"/api/purchases/{po.json()['id']}/receive", headers=self.h, json={
            "items": [{"item_id": item["id"], "quantity_received": qty, "batch_number": f"RR-{tag}", "expiry_date": EXPIRY}]})
        self.assertEqual(r.status_code, 200, r.text)

    def _actual(self):
        db = SessionLocal()
        try:
            out = {}
            for b in db.query(MedicineBatch).filter(MedicineBatch.status == "active", MedicineBatch.medicine_id.in_(self.meds)).all():
                tpb = self.meds[b.medicine_id]
                out[(b.branch_id, b.medicine_id)] = out.get((b.branch_id, b.medicine_id), 0) + b.quantity * tpb + (b.loose_units or 0)
            return out
        finally:
            db.close()

    def test_random_walk_keeps_the_shelf_honest(self):
        rng = random.Random(20261201)
        oplog = []
        # start from whatever is already on the shelf (test order is alphabetical, another test in this
        # class may have left stock): the walk tracks only what its own operations change
        expected = self._actual()
        sales = {}     # sale_id -> {branch, med, usize, item_id, sold, remaining, refunded, partialed}
        refunded = set()
        partial_returns = 0
        meds = sorted(self.meds)

        def add(branch, med, tablets):
            expected[(branch, med)] = expected.get((branch, med), 0) + tablets

        n = 0
        for step in range(70):
            n += 1
            roll = rng.random()
            med = rng.choice(meds)
            tpb = self.meds[med]
            branch = rng.choice(self.branches)
            if roll < 0.35:  # receive 1-5 boxes
                qty = rng.randint(1, 5)
                self._receive(med, branch, qty, f"{n}")
                add(branch, med, qty * tpb)
                oplog.append(f"{step}: receive {qty}b med {med} br {branch}")
            elif roll < 0.65:  # sell what the log says is there, in a random allowed unit
                units = ["box"] + (["strip"] if FORMS[meds.index(med)][0] > 1 else []) + (["tablet"] if tpb > 1 else [])
                unit = rng.choice(units)
                usize = tpb if unit == "box" else (FORMS[meds.index(med)][1] if unit == "strip" else 1)
                have = expected.get((branch, med), 0)
                if have < usize:
                    continue
                qty = rng.randint(1, max(1, min(4, have // usize)))
                r = self.c.post("/api/sales", headers=self.h, json={
                    "branch_id": branch, "items": [{"medicine_id": med, "quantity": qty, "unit": unit}],
                    "payment_method": "cash", "amount_paid": 100000})
                self.assertEqual(r.status_code, 200, f"step {step}: {r.text}")
                body = r.json()
                sales[body["id"]] = {"branch": branch, "med": med, "usize": usize,
                                     "item_id": body["items"][0]["id"], "sold": qty, "remaining": qty,
                                     "refunded": False, "partialed": False}
                add(branch, med, -qty * usize)
                oplog.append(f"{step}: sale {body['id']} {qty}{unit} med {med} br {branch} (-{qty*usize})")
            elif roll < 0.78:  # transfer boxes between the branches, then receive or cancel
                other = self.branches[1] if branch == self.branches[0] else self.branches[0]
                have = expected.get((branch, med), 0)
                if have < tpb:
                    continue
                qty = rng.randint(1, max(1, min(3, have // tpb)))
                r = self.c.post("/api/transfers/ship", headers=self.h, json={
                    "medicine_id": med, "from_branch_id": branch, "to_branch_id": other, "quantity": qty})
                self.assertEqual(r.status_code, 200, f"step {step}: {r.text}")
                add(branch, med, -qty * tpb)
                tid = r.json()["id"]
                if rng.random() < 0.5:
                    r2 = self.c.post(f"/api/transfers/{tid}/receive", headers=self.h)
                    self.assertEqual(r2.status_code, 200, f"step {step}: {r2.text}")
                    add(other, med, qty * tpb)
                    oplog.append(f"{step}: transfer {tid} recv {qty}b med {med} {branch}->{other}")
                else:
                    r2 = self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h)
                    self.assertEqual(r2.status_code, 200, f"step {step}: {r2.text}")
                    add(branch, med, qty * tpb)
                    oplog.append(f"{step}: transfer {tid} cancel {qty}b med {med} {branch}->{other}")
            elif roll < 0.86:  # full-refund a random past sale that saw no partial returns
                open_sales = [s for s in sales if not sales[s]["refunded"] and not sales[s]["partialed"]]
                if not open_sales:
                    continue
                sid = rng.choice(open_sales)
                r = self.c.post(f"/api/sales/{sid}/refund", headers=self.h)
                self.assertEqual(r.status_code, 200, f"step {step}: {r.text}")
                refunded.add(sid)
                sales[sid]["refunded"] = True
                add(sales[sid]["branch"], sales[sid]["med"], sales[sid]["sold"] * sales[sid]["usize"])
                oplog.append(f"{step}: refund sale {sid} (+{sales[sid]['sold']*sales[sid]['usize']}) med {sales[sid]['med']} br {sales[sid]['branch']}")
            elif roll < 0.93:  # partial-return a random slice of a random past sale
                open_sales = [s for s in sales if not sales[s]["refunded"] and sales[s]["remaining"] > 0]
                if not open_sales:
                    continue
                sid = rng.choice(open_sales)
                it = sales[sid]
                qty = rng.randint(1, it["remaining"])
                r = self.c.post(f"/api/sales/{sid}/returns", headers=self.h,
                                json={"items": [{"sale_item_id": it["item_id"], "quantity": qty}], "reason": "recon"})
                self.assertEqual(r.status_code, 200, f"step {step}: {r.text}")
                it["remaining"] -= qty
                it["partialed"] = True
                partial_returns += 1
                add(it["branch"], it["med"], qty * it["usize"])
                oplog.append(f"{step}: partial-return sale {sid} {qty}u med {it['med']} br {it['branch']} (+{qty*it['usize']})")
            else:  # dispose one live batch entirely
                db = SessionLocal()
                try:
                    b = (db.query(MedicineBatch)
                         .filter(MedicineBatch.status == "active", MedicineBatch.medicine_id.in_(self.meds),
                                 (MedicineBatch.quantity > 0) | (MedicineBatch.loose_units > 0))
                         .order_by(MedicineBatch.id).offset(rng.randint(0, 2)).first())
                    if b is None:
                        continue
                    bid, br, mid = b.id, b.branch_id, b.medicine_id
                    tabs = b.quantity * self.meds[mid] + (b.loose_units or 0)
                finally:
                    db.close()
                r = self.c.post(f"/api/expirations/{bid}/action?action=dispose&reason=recon", headers=self.h)
                self.assertEqual(r.status_code, 200, f"step {step}: {r.text}")
                add(br, mid, -tabs)
                oplog.append(f"{step}: dispose batch {bid} med {mid} br {br} (-{tabs})")
            if step % 10 == 0:
                try:
                    self._assert_reconciled(expected, step)
                except AssertionError:
                    print("\n".join(oplog))
                    db = SessionLocal()
                    try:
                        for b in db.query(MedicineBatch).filter(MedicineBatch.medicine_id == 24).order_by(MedicineBatch.id).all():
                            print("batch", b.id, "br", b.branch_id, "qty", b.quantity, "loose", b.loose_units, "status", b.status, "lot", b.batch_number)
                        from app.models import StockMovement
                        for mv in db.query(StockMovement).filter(StockMovement.medicine_id == 24).order_by(StockMovement.id).all():
                            print("mv", mv.id, mv.movement_type, mv.quantity_change, "br", mv.branch_id, "batch", mv.batch_id, mv.reference_type, mv.reference_id, (mv.reason or "")[:60])
                    finally:
                        db.close()
                    raise
        self._assert_reconciled(expected, "final")
        self.assertGreater(len(sales), 5, "the walk must actually exercise sales")
        self.assertGreater(len(refunded), 1, "the walk must actually exercise refunds")
        self.assertGreater(partial_returns, 1, "the walk must actually exercise partial returns")

    def test_full_refund_after_disposal_lands_in_a_live_sibling(self):
        # sale -> the sold-from batch is disposed -> full refund must not resurrect stock inside the dead row
        med = next(m for m in self.meds if self.meds[m] == 1)  # box-only medicine keeps the arithmetic trivial
        branch = self.branches[0]
        self._receive(med, branch, 2, "FOCUSED")
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": branch, "items": [{"medicine_id": med, "quantity": 1}],
            "payment_method": "cash", "amount_paid": 1000})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        db = SessionLocal()
        try:
            from app.models import SaleItem
            bid = db.query(SaleItem).filter(SaleItem.sale_id == sid).first().batch_id
        finally:
            db.close()
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose&reason=recall", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/sales/{sid}/refund", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            from app.models import StockMovement
            dead = db.query(MedicineBatch).get(bid)
            self.assertEqual((dead.quantity, dead.status), (0, "disposed"), "the disposed row stays dead and empty")
            sib = (db.query(MedicineBatch)
                   .filter(MedicineBatch.medicine_id == med, MedicineBatch.branch_id == branch,
                           MedicineBatch.id != bid, MedicineBatch.status == "active",
                           MedicineBatch.quantity == 1).all())
            self.assertEqual(len(sib), 1, "the refunded box sits in one live sibling of the lot")
            mv = (db.query(StockMovement)
                  .filter(StockMovement.reference_type == "REFUND", StockMovement.reference_id == sid)
                  .order_by(StockMovement.id.desc()).first())
            self.assertEqual(mv.batch_id, sib[0].id, "the refund movement names the row that received the goods")
        finally:
            db.close()


    def _assert_reconciled(self, expected, step):
        actual = self._actual()
        keys = set(expected) | set(actual)
        drift = {k: (expected.get(k, 0), actual.get(k, 0)) for k in keys
                 if expected.get(k, 0) != actual.get(k, 0)}
        self.assertEqual(drift, {}, f"step {step}: (expected, actual) sellable tablets differ: {drift}")


if __name__ == "__main__":
    unittest.main()
