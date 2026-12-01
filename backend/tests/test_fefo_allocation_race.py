"""Concurrent batch/FEFO allocation race conditions (service level, isolated DB).

Several terminals allocate from the same batches at the same moment. The guards under test:
the atomic conditional UPDATE in atomic_deduct_batch (a losing terminal retries instead of
overselling), the populate_existing() re-read on the PostgreSQL path (a sale committed after
the stock check must be seen), and the FEFO prefix (expired and later-expiry stock is only
touched after earlier stock is gone). Runs on SQLite. The service functions take no lock
themselves (callers hold WRITE_LOCK on SQLite, PostgreSQL gets row locks), so the burst test
threads race for real and the atomic conditional UPDATE is the only guard, exactly as with
several PostgreSQL workers. Query-count flatness uses the before_cursor_execute counter
pattern from tests/test_pos_history_perf.py.
"""
import os
import sys
import tempfile
import threading
import unittest
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_feforace_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.shared.services import (  # noqa: E402
    allocate_fefo_batches,
    allocate_fefo_tablets,
    atomic_deduct_batch,
    deduct_tablets,
)

TPB = 20  # strips_per_box * tablets_per_strip of the seeded medicine


def _count_statements(fn):
    n = {"v": 0}

    def cnt(*a, **k):
        n["v"] += 1

    event.listen(engine, "before_cursor_execute", cnt)
    try:
        out = fn()
    finally:
        event.remove(engine, "before_cursor_execute", cnt)
    return out, n["v"]


class FefoAllocationRaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            br = Branch(name_en="Race B", name_ar="فرع", code="FR-" + uuid.uuid4().hex[:8], is_active=True)
            db.add(br)
            db.flush()
            cls.branch_id = br.id
            db.commit()
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _medicine_with_batches(self, quantities_days, loose=0):
        """A fresh medicine with one batch per (quantity, days-to-expiry) pair; expired pairs allowed."""
        db = SessionLocal()
        try:
            med = Medicine(name_en="Race Med", name_ar="دواء", barcode="FR-" + uuid.uuid4().hex[:8],
                           purchase_price=1, selling_price=2, strips_per_box=2, tablets_per_strip=10, is_active=True)
            db.add(med)
            db.flush()
            ids = []
            for i, (qty, days) in enumerate(quantities_days):
                b = MedicineBatch(medicine_id=med.id, branch_id=self.branch_id, batch_number=f"FR{i}-" + uuid.uuid4().hex[:6],
                                  expiry_date=clock.today() + timedelta(days=days), quantity=qty, initial_quantity=qty,
                                  loose_units=loose if i == 0 else 0, purchase_price=1, status="active")
                db.add(b)
                db.flush()
                ids.append(b.id)
            db.commit()
            return med.id, ids
        finally:
            db.close()

    def _quantities(self, batch_ids):
        db = SessionLocal()
        try:
            return [db.get(MedicineBatch, bid).quantity for bid in batch_ids]
        finally:
            db.close()

    def test_TC_FEFO_RACE_01_concurrent_terminals_conserve_stock_and_fefo_prefix(self):
        # An expired batch with the earliest expiry must stay untouched while 8 terminals race for 10 boxes.
        med_id, ids = self._medicine_with_batches([(4, -10), (2, 100), (3, 200), (5, 300)])
        expired_id, live_ids = ids[0], ids[1:]
        initial = 10
        threads_n, want = 8, 2
        gate = threading.Barrier(threads_n)
        taken = [None] * threads_n  # boxes each terminal actually sold
        errors = []

        def terminal(slot):
            try:
                gate.wait()
                got = 0
                for _ in range(6):  # retry like a terminal whose sale raced another till
                    db = SessionLocal()
                    try:
                        allocs = allocate_fefo_batches(db, med_id, self.branch_id, want - got)
                        for batch, take in allocs:
                            atomic_deduct_batch(db, batch.id, take)
                        db.commit()
                        got += sum(t for _, t in allocs)
                        break
                    except ValueError:
                        db.rollback()  # lost the race: stock changed under us, re-read and retry
                    finally:
                        db.close()
                taken[slot] = got
            except Exception as exc:  # a guard that raised something else is a failure, not a race loss
                errors.append(exc)

        ts = [threading.Thread(target=terminal, args=(i,)) for i in range(threads_n)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [])
        final_live = self._quantities(live_ids)
        self.assertEqual(taken.count(None), 0, taken)
        self.assertEqual(sum(taken), initial, f"sold {sum(taken)} of {initial}: stock appeared or vanished")
        self.assertEqual(final_live, [0, 0, 0], "8 terminals x 2 boxes must drain exactly the 10 live boxes")
        self.assertTrue(all(q >= 0 for q in final_live), final_live)
        self.assertEqual(self._quantities([expired_id]), [4], "expired batch was touched during the race")

    def test_TC_FEFO_RACE_02_pg_path_re_reads_rows_stale_since_the_stock_check(self):
        # The PostgreSQL path (populate_existing) must see a sale committed after the batch row was first read.
        # Patching IS_SQLITE runs that code path on SQLite, where with_for_update() is a no-op.
        med_id, ids = self._medicine_with_batches([(5, 400)], loose=0)
        batch_id = ids[0]
        db = SessionLocal()
        try:
            med = db.get(Medicine, med_id)
            stale = db.get(MedicineBatch, batch_id)  # the stock check read this row
            boxes_before = stale.quantity
            other = SessionLocal()
            try:
                atomic_deduct_batch(other, batch_id, 1)  # another terminal sells one box
                b2 = other.get(MedicineBatch, batch_id)
                deduct_tablets(b2, 7, TPB)  # and seven tablets
                other.commit()
            finally:
                other.close()
            with mock.patch("app.shared.services.IS_SQLITE", False):
                box_alloc = allocate_fefo_batches(db, med_id, self.branch_id, 1)
                tab_alloc = allocate_fefo_tablets(db, med, self.branch_id, 1)
            fresh_boxes = box_alloc[0][0].quantity
            fresh_tablets = tab_alloc[0][0].quantity * TPB + (tab_alloc[0][0].loose_units or 0)
            # 5 boxes - 1 sold whole - 1 opened by the 7-tablet sale = 3 full boxes, 73 tablets left.
            # The stale first read still holds 5 boxes / 100 tablets.
            self.assertEqual(fresh_boxes, boxes_before - 2, "stale ORM quantity survived the PG-path re-read")
            self.assertEqual(fresh_tablets, boxes_before * TPB - TPB - 7)
        finally:
            db.close()

    def test_TC_FEFO_RACE_03_losing_terminal_is_refused_not_negative(self):
        # Terminal A plans a deduction; terminal B commits it first; A's write must fail cleanly.
        med_id, ids = self._medicine_with_batches([(3, 400)])
        batch_id = ids[0]
        with SessionLocal() as planner:
            plan = allocate_fefo_batches(planner, med_id, self.branch_id, 3)
            self.assertEqual(sum(t for _, t in plan), 3)
        other = SessionLocal()
        try:
            atomic_deduct_batch(other, batch_id, 3)
            other.commit()
        finally:
            other.close()
        db = SessionLocal()
        try:
            with self.assertRaises(ValueError):
                atomic_deduct_batch(db, batch_id, 3)
            db.rollback()
            self.assertEqual(self._quantities([batch_id]), [0], "losing terminal drove stock negative")
            batch = db.get(MedicineBatch, batch_id)
            with self.assertRaises(ValueError):
                deduct_tablets(batch, 1, TPB)
        finally:
            db.close()

    def test_TC_FEFO_RACE_04_allocation_query_count_is_flat_in_batch_count(self):
        # FEFO allocation is one SELECT no matter how many batches it walks: no N+1 under load.
        med_id, _ids = self._medicine_with_batches([(2, 100)])

        def alloc(qty):
            with SessionLocal() as db:
                return allocate_fefo_batches(db, med_id, self.branch_id, qty)

        _, small = _count_statements(lambda: alloc(1))
        db = SessionLocal()
        try:
            for i in range(11):
                db.add(MedicineBatch(medicine_id=med_id, branch_id=self.branch_id,
                                     batch_number=f"FRX{i}-" + uuid.uuid4().hex[:6],
                                     expiry_date=clock.today() + timedelta(days=200 + i), quantity=2,
                                     initial_quantity=2, purchase_price=1, status="active"))
            db.commit()
        finally:
            db.close()
        allocs, big = _count_statements(lambda: alloc(20))
        self.assertEqual(sum(t for _, t in allocs), 20)
        self.assertEqual(small, big, f"allocation statements grew with batch count: {small} vs {big}")
        self.assertEqual(small, 1, f"allocation is a single SELECT, got {small} statements")


if __name__ == "__main__":
    unittest.main()
