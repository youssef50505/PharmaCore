"""Read-only dry run of migration 0068_ledger_base_units on the database in DATABASE_URL. Changes nothing.

Run it on a database that is still on revision 0066 (or any copy of it) before upgrading. It uses the very rule the
migration uses and prints, per batch, the ledger sum in tablets after conversion against what the shelf holds
(quantity x units_per_box + loose_units), every refund row with the unit it was resolved to, and every row the rule
cannot classify. Exit code 1 when a row is unclassifiable or a batch does not reconcile.

Usage (from backend/):  python scripts/ledger_base_units_dry_run.py [--quiet-batches]
"""
import importlib.util
import sys
from pathlib import Path

import sqlalchemy as sa

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.database import engine  # noqa: E402

spec = importlib.util.spec_from_file_location("ledger_base_units", ROOT / "migrations" / "versions" / "0068_ledger_base_units.py")
mig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mig)


def main() -> int:
    quiet = "--quiet-batches" in sys.argv
    with engine.connect() as conn:
        tx = conn.begin()  # nothing here writes; the transaction is rolled back at the end all the same
        try:
            rows = mig.classify(conn)
            qty = dict(conn.execute(sa.text("SELECT id, quantity_change FROM stock_movements")).fetchall())
            info = {r[0]: r for r in conn.execute(sa.text("SELECT id, batch_id, medicine_id, movement_type, reference_type, reference_id, reason FROM stock_movements")).fetchall()}
            by_batch: dict = {}
            for mid, factor, rule, upb in rows:
                if info[mid][1] is not None and factor is not None:
                    by_batch[info[mid][1]] = by_batch.get(info[mid][1], 0) + qty[mid] * factor
                elif info[mid][1] is not None:
                    by_batch.setdefault(info[mid][1], 0)
                    by_batch[info[mid][1]] += qty[mid]  # unclassified: stored number as is
            shelf = conn.execute(sa.text(
                "SELECT b.id, b.medicine_id, b.batch_number, b.quantity, COALESCE(b.loose_units, 0), "
                "(CASE WHEN COALESCE(d.strips_per_box, 1) > 1 THEN d.strips_per_box ELSE 1 END) "
                "* (CASE WHEN COALESCE(d.tablets_per_strip, 1) > 1 THEN d.tablets_per_strip ELSE 1 END) "
                "FROM medicine_batches b LEFT JOIN medicines d ON d.id = b.medicine_id ORDER BY b.id")).fetchall()
        finally:
            tx.rollback()

    bad_batches = 0
    print(f"== per batch: ledger sum in tablets after conversion vs quantity x units_per_box + loose_units ({len(shelf)} batches)")
    for bid, med, number, q, loose, upb in shelf:
        ledger = by_batch.get(bid, 0)
        expected = q * upb + loose
        ok = ledger == expected
        bad_batches += 0 if ok else 1
        if not quiet or not ok:
            print(f"batch {bid:6} med {med:6} {str(number)[:18]:18} ledger={ledger:8} shelf={expected:8} ({q} x {upb} + {loose}) {'OK' if ok else 'DRIFT ' + str(ledger - expected)}")
    print(f"batches that reconcile: {len(shelf) - bad_batches} / {len(shelf)}; drifting: {bad_batches}")

    refunds = [r for r in rows if info[r[0]][3] == "refund"]
    print(f"\n== every refund row ({len(refunds)}): id, reference, stored -> tablets, rule")
    for mid, factor, rule, upb in refunds:
        i = info[mid]
        conv = "UNCLASSIFIED" if factor is None else f"{qty[mid] * factor}"
        print(f"movement {mid:7} {str(i[4]):7} #{i[5]} batch {i[1]} stored={qty[mid]} -> {conv} (x{factor}) {rule}")

    unclassified = [r for r in rows if r[1] is None]
    print(f"\n== rows the rule cannot classify ({len(unclassified)}); they keep their stored number, units_per_box stays NULL")
    for mid, _f, rule, upb in unclassified:
        i = info[mid]
        print(f"movement {mid:7} type={i[3]} ref={i[4]}#{i[5]} batch={i[1]} stored={qty[mid]} reason={str(i[6])[:70]!r} :: {rule}")
    return 1 if unclassified or bad_batches else 0


if __name__ == "__main__":
    sys.exit(main())
