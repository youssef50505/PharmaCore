"""Shift every stored DateTime column by N hours. Reversible (run again with the opposite sign).

Why: before the Africa/Cairo change the app stored the SERVER's local time. A server running in UTC
(Docker, Vercel) stored UTC, which is 2 hours behind Cairo in winter (3 in summer). Run this ONCE on
such a database to make old rows match the new Cairo wall-clock rows. Skip it if the server already ran
in Cairo time (a pharmacy PC, start.bat). Check first: compare the newest sale's created_at to the real time.

Usage (from backend/):
  python scripts/shift_stored_times.py --hours 2              # dry run: counts only, changes nothing
  python scripts/shift_stored_times.py --hours 2 --apply      # sqlite: makes a backup copy first
  python scripts/shift_stored_times.py --hours -2 --apply     # rollback (use the same --force-marker rule below)
PostgreSQL: take a pg_dump first and pass --i-took-a-backup. Everything runs in ONE transaction, so a
failure changes nothing. A marker row in sequence_counters ("tz_shift_hours") stops an accidental second run
(the rollback run removes it). Date columns are not touched.
"""
import argparse
import shutil
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import DateTime, text, update, select  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import IS_SQLITE, engine  # noqa: E402
from app.models import Base  # noqa: E402

MARKER = "tz_shift_hours"


def datetime_columns():
    for table in Base.metadata.sorted_tables:
        pk = list(table.primary_key.columns)
        if len(pk) != 1:
            continue
        cols = [c for c in table.columns if isinstance(c.type, DateTime)]
        if cols:
            yield table, pk[0], cols


def run(hours: int, apply: bool, bind=None) -> dict:
    """Returns {table.column: rows changed}. Raises on a repeated shift. Commits only when apply is true."""
    bind = bind or engine
    delta = timedelta(hours=hours)
    report = {}
    with bind.connect() as conn:
        trans = conn.begin()
        try:
            has_marker = conn.execute(text("SELECT 1 FROM sequence_counters WHERE name = :n"), {"n": MARKER}).first()
            if hours > 0 and has_marker:
                raise RuntimeError("Already shifted once (marker exists). Roll back first with the negative value.")
            for table, pk, cols in datetime_columns():
                for col in cols:
                    rows = conn.execute(select(pk, col).where(col.is_not(None))).all()
                    for rid, val in rows:
                        conn.execute(update(table).where(pk == rid).values({col.name: val + delta}))
                    report[f"{table.name}.{col.name}"] = len(rows)
            if apply:
                if hours > 0:
                    conn.execute(text("INSERT INTO sequence_counters (name, current_value) VALUES (:n, :v)"), {"n": MARKER, "v": hours})
                else:
                    conn.execute(text("DELETE FROM sequence_counters WHERE name = :n"), {"n": MARKER})
                trans.commit()
            else:
                trans.rollback()
        except Exception:
            trans.rollback()
            raise
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--i-took-a-backup", action="store_true", help="required for PostgreSQL with --apply")
    a = ap.parse_args()
    if a.apply:
        if IS_SQLITE:
            src = Path(engine.url.database)
            dst = src.with_name(f"{src.name}.before-tz-shift-{clock.now():%Y%m%d_%H%M%S}")
            shutil.copy2(src, dst)
            print(f"Backup: {dst}")
        elif not a.i_took_a_backup:
            print("PostgreSQL: take a pg_dump first, then pass --i-took-a-backup.")
            return 2
    report = run(a.hours, a.apply)
    for k, v in report.items():
        if v:
            print(f"{k}: {v} rows")
    print(("APPLIED" if a.apply else "DRY RUN (nothing changed)") + f": {sum(report.values())} values, {a.hours:+d}h")
    return 0


if __name__ == "__main__":
    sys.exit(main())
