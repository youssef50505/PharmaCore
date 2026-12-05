"""Stock Transfers page (transit flow) test matrix.

Covers the /api/transfers/* endpoints behind the Transfers page:
happy paths, role/deny matrix, branch scoping, full-pour receive (no partial),
cancel/receive state machine, idempotency under parallel calls, loose units,
FEFO/expiry handling, and stock-ledger effects. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_trmatrix_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'trmatrix.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),          # owner, branch main
    "pharmacist": ("pharmacist", "pharma123"),  # pharmacist, branch main
    "inventory": ("inventory", "inv123"),    # pharmacist, branch maadi (2nd branch)
    "cashier": ("cashier", "cash123"),       # role assistant, branch main
    "assistant": ("assistant", "assist123"),  # role assistant, branch main
    "delivery": ("delivery", "deliver123"),  # role delivery, branch main
}


def burst(fn, n):
    """Fire fn() from n threads released together; return the list of results."""
    out, gate = [], threading.Barrier(n)

    def go():
        gate.wait()
        out.append(fn())

    ts = [threading.Thread(target=go) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return out


class TransfersMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branches = db.query(Branch).order_by(Branch.id).all()
            cls.main, cls.maadi, cls.zayed = (b.id for b in branches[:3])
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for key, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login {u}: {r.text}"
            cls.h[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- helpers -------------------------------------------------------------

    def stock(self, qtys, branch=None, loose=0, expired_first=False):
        """A medicine with one batch per quantity. Returns (medicine_id, [batch_ids])."""
        type(self).n += 1
        tag = f"TM-{self.n}"
        branch = self.main if branch is None else branch
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         strips_per_box=2, tablets_per_strip=10, purchase_price=5, selling_price=9, min_stock=1)
            db.add(m)
            db.flush()
            ids = []
            for i, q in enumerate(qtys):
                expiry = clock.today() + timedelta(days=100 + 50 * i)
                if expired_first and i == 0:
                    expiry = clock.today() - timedelta(days=1)
                b = MedicineBatch(medicine_id=m.id, branch_id=branch, batch_number=f"{tag}-{i}",
                                  expiry_date=expiry, quantity=q, initial_quantity=max(q, 1),
                                  loose_units=loose if i == 0 else 0,
                                  purchase_price=5, selling_price=9, status="active")
                db.add(b)
                db.flush()
                ids.append(b.id)
            db.commit()
            return m.id, ids
        finally:
            db.close()

    def qty(self, med, branch):
        db = SessionLocal()
        try:
            return sum(b.quantity for b in db.query(MedicineBatch)
                       .filter(MedicineBatch.medicine_id == med, MedicineBatch.branch_id == branch))
        finally:
            db.close()

    def loose(self, med, branch):
        db = SessionLocal()
        try:
            return sum(b.loose_units for b in db.query(MedicineBatch)
                       .filter(MedicineBatch.medicine_id == med, MedicineBatch.branch_id == branch))
        finally:
            db.close()

    def moves(self, med):
        db = SessionLocal()
        try:
            return [(m.branch_id, m.movement_type, m.quantity_change, float(m.unit_cost or 0), m.reason, m.user_id)
                    for m in db.query(StockMovement).filter(StockMovement.medicine_id == med)]
        finally:
            db.close()

    def ship(self, role, med, src, dst, q, **kw):
        body = {"from_branch_id": src, "to_branch_id": dst, "medicine_id": med, "quantity": q}
        body.update(kw)
        return self.c.post("/api/transfers/ship", json=body, headers=self.h[role])

    def ship_ok(self, med, src, dst, q, role="admin"):
        r = self.ship(role, med, src, dst, q)
        self.assertEqual((r.status_code, r.json().get("status")), (200, "in_transit"), r.text)
        return r.json()["id"]

    def receive(self, role, tid):
        return self.c.post(f"/api/transfers/{tid}/receive", headers=self.h[role])

    def cancel(self, role, tid):
        return self.c.post(f"/api/transfers/{tid}/cancel", headers=self.h[role])

    def listed(self, role):
        r = self.c.get("/api/transfers/in-transit", headers=self.h[role])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # --- happy paths ---------------------------------------------------------

    def test_ship_receive_full_flow_with_ledger(self):
        med, _ = self.stock([6])
        tid = self.ship_ok(med, self.main, self.maadi, 6)
        self.assertEqual((self.qty(med, self.main), self.qty(med, self.maadi)), (0, 0))
        row = next(t for t in self.listed("admin") if t["id"] == tid)
        self.assertEqual((row["quantity"], row["from_branch_id"], row["to_branch_id"]), (6, self.main, self.maadi))
        self.assertEqual(len(row["batches"]), 1)
        r = self.receive("admin", tid)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "completed"), r.text)
        self.assertEqual((self.qty(med, self.main), self.qty(med, self.maadi)), (0, 6))
        self.assertFalse(any(t["id"] == tid for t in self.listed("admin")))
        ms = self.moves(med)
        out = [m for m in ms if m[1] == "transfer_out"]
        inn = [m for m in ms if m[1] == "transfer_in"]
        self.assertEqual([(m[0], m[2], m[3]) for m in out], [(self.main, -6 * 20, 5.0)]  # the ledger counts tablets: boxes of 20)
        self.assertEqual([(m[0], m[2], m[3]) for m in inn], [(self.maadi, 6 * 20, 5.0)])
        self.assertEqual(sum(m[2] for m in ms), 0)  # ledger balanced across branches
        self.assertTrue(all(f"TR-" in m[4] for m in ms))

    def test_ship_cancel_returns_stock_to_same_batch_with_ledger(self):
        med, ids = self.stock([5])
        tid = self.ship_ok(med, self.main, self.maadi, 5)
        r = self.cancel("admin", tid)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "cancelled"), r.text)
        self.assertEqual((self.qty(med, self.main), self.qty(med, self.maadi)), (5, 0))
        db = SessionLocal()
        try:  # the units went back onto the batch they left, not a new row
            b = db.query(MedicineBatch).get(ids[0])
            self.assertEqual(b.quantity, 5)
        finally:
            db.close()
        ms = self.moves(med)
        self.assertEqual(sum(m[2] for m in ms if m[0] == self.main), 0)   # out then back in
        self.assertEqual(sum(m[2] for m in ms if m[0] == self.maadi), 0)  # never landed
        self.assertEqual(sorted(m[1] for m in ms), ["transfer_in", "transfer_out"])

    # --- role / deny matrix --------------------------------------------------

    def test_role_matrix_all_endpoints(self):
        med, _ = self.stock([30])
        tid = self.ship_ok(med, self.main, self.maadi, 5)
        for role in ("cashier", "assistant", "delivery"):
            self.assertEqual(self.ship(role, med, self.main, self.maadi, 1).status_code, 403, role)
            self.assertEqual(self.receive(role, tid).status_code, 403, role)
            self.assertEqual(self.cancel(role, tid).status_code, 403, role)
            r = self.c.get("/api/transfers/in-transit", headers=self.h[role])
            self.assertEqual(r.status_code, 403, role)
        # allowed roles pass the gate on the non-ship endpoints (each on its own branch's side).
        # Staff SHIPPING is 403 today - pinned, owner question (v): see test_staff_ship pin below.
        self.assertEqual(self.c.get("/api/transfers/in-transit", headers=self.h["pharmacist"]).status_code, 200)
        self.assertEqual(self.receive("inventory", tid).status_code, 200)   # destination branch confirms
        tid_back = self.ship_ok(med, self.maadi, self.main, 1)  # shipped by the owner
        self.assertEqual(self.receive("pharmacist", tid_back).status_code, 200)  # pharmacist confirms at main
        tid2 = self.ship_ok(med, self.main, self.maadi, 2)
        self.assertEqual(self.cancel("pharmacist", tid2).status_code, 200)  # source branch cancels
        # unauthenticated
        self.assertEqual(self.c.get("/api/transfers/in-transit").status_code, 401)
        self.assertEqual(self.c.post("/api/transfers/ship", json={}).status_code, 401)
        self.assertEqual(self.c.post(f"/api/transfers/{tid2}/receive").status_code, 401)

    # --- branch scoping ------------------------------------------------------

    def test_branch_scoping_ship_receive_cancel(self):
        med, _ = self.stock([20])
        # a maadi pharmacist cannot ship stock out of main
        r = self.ship("inventory", med, self.main, self.maadi, 1)
        self.assertEqual((r.status_code, r.json()["code"]), (403, "branch_forbidden"), r.text)
        # main -> maadi: the destination branch confirms, the source branch cancels; not vice versa
        tid = self.ship_ok(med, self.main, self.maadi, 5)
        self.assertEqual(self.receive("pharmacist", tid).status_code, 403)  # main user cannot confirm for maadi
        self.assertEqual(self.cancel("inventory", tid).status_code, 403)    # maadi user cannot cancel a main shipment
        self.assertEqual(self.receive("inventory", tid).status_code, 200)   # destination confirms
        tid2 = self.ship_ok(med, self.main, self.maadi, 5)
        self.assertEqual(self.cancel("pharmacist", tid2).status_code, 200)  # source cancels
        # admin reaches every branch
        tid3 = self.ship_ok(med, self.main, self.maadi, 5)
        self.assertEqual(self.receive("admin", tid3).status_code, 200)

    def test_branch_scoping_in_transit_list(self):
        med, _ = self.stock([40])
        t_mm = self.ship_ok(med, self.main, self.maadi, 2)    # touches main + maadi
        t_mz = self.ship_ok(med, self.main, self.zayed, 2)    # touches main + zayed
        med2, _ = self.stock([9], branch=self.maadi)
        # shipped by the owner; staff ship is pinned 403 pending owner question (v)
        t_iz = self.ship_ok(med2, self.maadi, self.zayed, 2)  # touches maadi + zayed only
        admin_ids = {t["id"] for t in self.listed("admin")}
        self.assertTrue({t_mm, t_mz, t_iz} <= admin_ids)  # owner sees all
        main_ids = {t["id"] for t in self.listed("pharmacist")}
        self.assertIn(t_mm, main_ids)
        self.assertIn(t_mz, main_ids)
        self.assertNotIn(t_iz, main_ids)  # not this user's branch on either side
        maadi_ids = {t["id"] for t in self.listed("inventory")}
        self.assertIn(t_mm, maadi_ids)
        self.assertNotIn(t_mz, maadi_ids)
        self.assertIn(t_iz, maadi_ids)

    def test_staff_ship_is_currently_forbidden_pending_owner_decision(self):
        # PINNED current behavior, owner question (v): the branch_scope middleware rejects any
        # ship whose to_branch_id is not the caller's branch, so today only the owner can ship
        # (transit_service.ship itself is built for staff: require_own_branch on the source).
        # If the owner approves staff shipping, flip these to 200 - a ready patch is parked.
        med, _ = self.stock([6])
        self.assertEqual(self.ship("pharmacist", med, self.main, self.maadi, 1).status_code, 403)
        med2, _ = self.stock([6], branch=self.maadi)
        self.assertEqual(self.ship("inventory", med2, self.maadi, self.main, 1).status_code, 403)
        self.assertEqual((self.qty(med, self.main), self.qty(med2, self.maadi)), (6, 6))  # nothing moved

    # --- full-pour receive, cancel states ------------------------------------

    def test_receive_is_full_pour_and_ignores_quantity_body(self):
        med, _ = self.stock([10])
        tid = self.ship_ok(med, self.main, self.maadi, 10)
        # there is no partial-receipt input: even a quantity in the body is ignored
        r = self.c.post(f"/api/transfers/{tid}/receive", json={"quantity": 1}, headers=self.h["admin"])
        self.assertEqual((r.status_code, r.json()["status"]), (200, "completed"), r.text)
        self.assertEqual(self.qty(med, self.maadi), 10)

    def test_closed_states_refuse_further_actions(self):
        med, _ = self.stock([12])
        tid = self.ship_ok(med, self.main, self.maadi, 6)
        self.assertEqual(self.receive("admin", tid).status_code, 200)
        for fn in (self.receive, self.cancel):
            r = fn("admin", tid)
            self.assertEqual((r.status_code, r.json()["code"]), (400, "transfer_not_in_transit"), r.text)
        self.assertEqual(self.qty(med, self.maadi), 6)  # nothing doubled or returned
        tid2 = self.ship_ok(med, self.main, self.maadi, 6)
        self.assertEqual(self.cancel("admin", tid2).status_code, 200)
        for fn in (self.receive, self.cancel):
            self.assertEqual(fn("admin", tid2).json()["code"], "transfer_not_in_transit")
        self.assertEqual(self.qty(med, self.main), 6)
        self.assertEqual(self.receive("admin", 999999).status_code, 404)
        self.assertEqual(self.cancel("admin", 999999).status_code, 404)

    # --- idempotency, including parallel -------------------------------------

    def test_sequential_double_receive_counts_stock_once(self):
        med, _ = self.stock([7])
        tid = self.ship_ok(med, self.main, self.maadi, 7)
        self.assertEqual(self.receive("admin", tid).status_code, 200)
        self.assertEqual(self.receive("admin", tid).status_code, 400)
        self.assertEqual(self.qty(med, self.maadi), 7)

    def test_parallel_receive_exactly_one_wins(self):
        med, _ = self.stock([12])
        tid = self.ship_ok(med, self.main, self.maadi, 12)
        results = burst(lambda: self.receive("admin", tid), 6)
        oks = [r for r in results if r.status_code == 200]
        self.assertEqual(len(oks), 1, [r.status_code for r in results])
        self.assertTrue(all(r.status_code == 400 for r in results if r.status_code != 200))
        self.assertEqual(self.qty(med, self.maadi), 12)  # poured exactly once
        self.assertEqual(sum(m[2] for m in self.moves(med) if m[1] == "transfer_in"), 12 * 20)

    def test_parallel_ship_never_oversells_stock(self):
        med, _ = self.stock([10])
        results = burst(lambda: self.ship("admin", med, self.main, self.maadi, 7), 2)
        codes = sorted(r.status_code for r in results)
        self.assertEqual(codes, [200, 400], [r.text for r in results])
        self.assertEqual(self.qty(med, self.main), 3)  # one shipment of 7 left the shelf
        self.assertEqual(self.qty(med, self.maadi), 0)
        mine = [t for t in self.listed("admin") if t["medicine_id"] == med]
        self.assertEqual(len(mine), 1)

    def test_parallel_receive_vs_cancel_ends_consistent(self):
        med, _ = self.stock([8])
        tid = self.ship_ok(med, self.main, self.maadi, 8)
        results = burst(lambda: self.receive("admin", tid), 3) + burst(lambda: self.cancel("admin", tid), 3)
        oks = [r for r in results if r.status_code == 200]
        self.assertEqual(len(oks), 1, [r.status_code for r in results])
        won = oks[0].json()["status"]
        if won == "completed":
            self.assertEqual((self.qty(med, self.main), self.qty(med, self.maadi)), (0, 8))
        else:
            self.assertEqual((won, self.qty(med, self.main), self.qty(med, self.maadi)), ("cancelled", 8, 0))
        self.assertEqual(sum(m[2] for m in self.moves(med)), 0)  # ledger balanced either way

    # --- loose units ---------------------------------------------------------

    def test_loose_units_stay_at_the_source(self):
        med, _ = self.stock([4], loose=7)  # 4 whole boxes + 7 loose tablets from an opened one
        tid = self.ship_ok(med, self.main, self.maadi, 4)
        self.assertEqual((self.loose(med, self.main), self.loose(med, self.maadi)), (7, 0))
        self.assertEqual(self.receive("admin", tid).status_code, 200)
        self.assertEqual((self.qty(med, self.main), self.qty(med, self.maadi)), (0, 4))
        self.assertEqual((self.loose(med, self.main), self.loose(med, self.maadi)), (7, 0))

    # --- FEFO / expiry -------------------------------------------------------

    def test_expired_stock_is_never_shipped(self):
        med, ids = self.stock([50, 5], expired_first=True)  # first batch expired yesterday
        r = self.ship("admin", med, self.main, self.maadi, 6)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "stock_insufficient"), r.text)
        self.assertEqual(self.qty(med, self.main), 55)  # a refused shipment changes nothing
        tid = self.ship_ok(med, self.main, self.maadi, 5)
        row = next(t for t in self.listed("admin") if t["id"] == tid)
        self.assertEqual(len(row["batches"]), 1)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(MedicineBatch).get(ids[0]).quantity, 50)  # expired batch untouched
            self.assertEqual(db.query(MedicineBatch).get(ids[1]).quantity, 0)
        finally:
            db.close()

    def test_fefo_split_across_batches_earliest_expiry_first(self):
        med, ids = self.stock([4, 10])  # batch 0 expires 50 days before batch 1
        tid = self.ship_ok(med, self.main, self.maadi, 7)
        row = next(t for t in self.listed("admin") if t["id"] == tid)
        self.assertEqual([b["quantity"] for b in row["batches"]], [4, 3])  # 4 from batch 0, 3 from batch 1
        self.assertEqual(self.receive("admin", tid).status_code, 200)
        db = SessionLocal()
        try:  # destination holds two batches with the same numbers and expiries
            dst = db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id == med, MedicineBatch.branch_id == self.maadi).all()
            self.assertEqual(sorted(b.quantity for b in dst), [3, 4])
        finally:
            db.close()

    def test_receive_into_disposed_destination_batch_opens_a_new_one(self):
        med, ids = self.stock([10])
        db = SessionLocal()
        try:  # destination already has that batch number/expiry, disposed
            src = db.query(MedicineBatch).get(ids[0])
            dead = MedicineBatch(medicine_id=med, branch_id=self.maadi, batch_number=src.batch_number,
                                 expiry_date=src.expiry_date, quantity=0, initial_quantity=0,
                                 purchase_price=5, selling_price=9, status="disposed")
            db.add(dead)
            db.commit()
            dead_id = dead.id
        finally:
            db.close()
        tid = self.ship_ok(med, self.main, self.maadi, 4)
        self.assertEqual(self.receive("admin", tid).status_code, 200)
        db = SessionLocal()
        try:
            dst = db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id == med, MedicineBatch.branch_id == self.maadi).order_by(MedicineBatch.id).all()
            self.assertEqual([(b.id, b.status, b.quantity) for b in dst],
                             [(dead_id, "disposed", 0), (dst[1].id, "active", 4)])
        finally:
            db.close()

    # --- validation / refusals -----------------------------------------------

    def test_validation_and_refusals(self):
        med, _ = self.stock([3])
        for bad in (0, -3, 100_000_001, "abc"):
            self.assertEqual(self.ship("admin", med, self.main, self.maadi, bad).status_code, 422, bad)
        r = self.ship("admin", med, self.main, self.maadi, 1, notes="x" * 256)
        self.assertEqual(r.status_code, 422)
        r = self.c.post("/api/transfers/ship", json={"from_branch_id": self.main, "to_branch_id": self.maadi},
                        headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)  # missing medicine_id and quantity
        self.assertEqual(self.ship("admin", med, self.main, self.main, 1).json()["code"], "transfer_same_branch")
        self.assertEqual(self.ship("admin", med, self.main, 999999, 1).status_code, 404)
        self.assertEqual(self.ship("admin", med, self.main, self.maadi, 99).json()["code"], "stock_insufficient")
        self.assertEqual(self.qty(med, self.main), 3)  # none of the refusals moved stock

    def test_inactive_branch_is_refused(self):
        med, _ = self.stock([3])
        db = SessionLocal()
        try:
            db.query(Branch).get(self.zayed).is_active = False
            db.commit()
        finally:
            db.close()
        try:
            r = self.ship("admin", med, self.main, self.zayed, 1)
            self.assertEqual((r.status_code, r.json()["code"]), (400, "transfer_branch_inactive"), r.text)
            r = self.ship("admin", med, self.zayed, self.main, 1)
            self.assertEqual((r.status_code, r.json()["code"]), (400, "transfer_branch_inactive"), r.text)
        finally:
            db = SessionLocal()
            try:
                db.query(Branch).get(self.zayed).is_active = True
                db.commit()
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
