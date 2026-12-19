"""Freeze the journal of every month the owner has already closed, once, and keep the difference it finds.

PR1 of the month freeze: this script writes the table, and nothing reads it yet. A month closed before the freeze
existed has no stored entries, so they are computed from the data as it stands today and stored with
`basis="backfilled"`. The figures the month was closed with are never overwritten: where they disagree with what the
data computes to now, the disagreement becomes its own log row with both figures, the difference and the day, instead of
one replacing the other.

Dry run by default: it prints, per month, the entry count, the figures stored at closing, the figures computed now and
the difference, and stores nothing at all - not the entries, not the log. `--write` stores the entries and the log row
of every month it looked at, so a run can be audited afterwards. Running it again changes nothing: a month that already
has stored entries is skipped and logged as skipped.

Usage (from backend/):
    python scripts/backfill_period_journal.py            # dry run: prints the numbers, stores nothing
    python scripts/backfill_period_journal.py --write    # freezes the months that have no stored entries yet
"""
import json
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import SessionLocal  # noqa: E402
from app.models import AccountingPeriodClose, PeriodJournalBackfillLog, PeriodJournalEntry  # noqa: E402
from app.modules.finance import ledger  # noqa: E402

# the same function the close itself used to store the month's summary: a backfilled month must be the figures the
# close would produce today, not a second implementation of them that can drift from it
from app.modules.finance.period_close import month_bounds, period_summary  # noqa: E402

_FIGURES = ("revenue", "tax_net", "cogs", "net_income", "total_debit", "total_credit")


def _entries(db, first, last):
    """The month's journal entries, numbered from 1, as the rows the table holds."""
    journal = ledger.journal(db, first, last)
    rows_in = journal.get("entries", []) if isinstance(journal, dict) else journal
    rows = []
    for seq, entry in enumerate(rows_in, start=1):
        day = entry["date"]
        if isinstance(day, str):
            day = date.fromisoformat(day[:10])
        lines = []
        for line in entry.get("lines", []):
            if isinstance(line, dict):  # the API's shape
                lines.append([line["account"], str(line["debit"]), str(line["credit"])])
            else:  # the ledger's own shape: (account, debit, credit)
                lines.append([line[0], str(line[1]), str(line[2])])
        rows.append({"seq": seq, "entry_date": day, "source": (entry.get("source") or "")[:32],
                     "memo": (entry.get("memo") or "")[:255], "lines": json.dumps(lines)})
    return rows


def _difference(stored: dict, computed: dict) -> dict:
    """{figure: {stored, computed, delta}} for every figure that moved by a piastre or more."""
    out = {}
    for key in _FIGURES:
        was, now = stored.get(key), computed.get(key)
        if was is None or now is None:
            continue
        if abs(float(now) - float(was)) >= 0.005:
            out[key] = {"stored": was, "computed": now, "delta": round(float(now) - float(was), 2)}
    return out


def _log(db, run_id, month, action, entry_count, stored, computed, difference, note):
    db.add(PeriodJournalBackfillLog(
        run_id=run_id, month=month, action=action, entry_count=entry_count,
        stored_summary=json.dumps(stored, ensure_ascii=False), computed_summary=json.dumps(computed, ensure_ascii=False),
        difference=json.dumps(difference, ensure_ascii=False), note=note[:255],
    ))


def main() -> int:
    write = "--write" in sys.argv
    run_id = str(uuid.uuid4())
    db = SessionLocal()
    looked = froze = skipped = 0
    try:
        print(f"{'month':8} {'entries':>7} {'stored net':>12} {'computed net':>13} {'difference':>11}")
        for row in db.query(AccountingPeriodClose).order_by(AccountingPeriodClose.month).all():
            looked += 1
            first, next_first = month_bounds(row.month)
            stored = json.loads(row.summary) if row.summary else {}
            computed = period_summary(db, first, next_first)
            difference = _difference(stored, computed)
            entries = _entries(db, first, next_first - timedelta(days=1))
            already = db.query(PeriodJournalEntry.month).filter(PeriodJournalEntry.month == row.month).first() is not None

            net_was, net_now = stored.get("net_income"), computed.get("net_income")
            moved = round(float(net_now) - float(net_was), 2) if net_was is not None and net_now is not None else 0.0
            print(f"{row.month:8} {len(entries):7d} {net_was if net_was is not None else '-':>12} {net_now:>13} {moved:>11}")
            if difference:
                print(f"         moved by figure: {json.dumps(difference, ensure_ascii=False)}")

            if already:
                skipped += 1
                if write:
                    _log(db, run_id, row.month, "skipped", len(entries), stored, computed, difference,
                         "the month already has stored entries; nothing changed")
                continue
            froze += 1
            if write:
                for entry in entries:
                    db.add(PeriodJournalEntry(month=row.month, basis="backfilled", **entry))
                _log(db, run_id, row.month, "froze", len(entries), stored, computed, difference, "")
                if difference:
                    _log(db, run_id, row.month, "difference", len(entries), stored, computed, difference,
                         "the summary stored at closing and the figures computed now disagree")

        if write:
            db.add(PeriodJournalBackfillLog(run_id=run_id, month=None, action="run", entry_count=froze,
                                            note=f"looked at {looked}, froze {froze}, skipped {skipped}"))
            db.commit()
        print(f"\n{'froze' if write else 'dry run, nothing written:'} looked at {looked} closed months, "
              f"{'froze' if write else 'would freeze'} {froze}, skipped {skipped} (run {run_id})")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
