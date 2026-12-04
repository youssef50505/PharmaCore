# Decision brief: what unit does the stock ledger count in?

Owner decision needed. Nothing has been changed. Written 2026-12-04 from a reproduction on the real backend.

## The problem

`stock_movements.quantity_change` has no unit. A box sale writes boxes, a tablet or strip sale writes tablets, in the
same column of the same batch. The batch itself is stored as `quantity` (boxes) plus `loose_units` (tablets).

Reproduction (demo data, medicine 1 set to 3 strips of 10 tablets, batch 1 holding 42 boxes), sales in this order:

| Sale | Ledger row written | Batch after (boxes + loose tablets) |
|---|---|---|
| 3 tablets | -3 | 41 + 27 |
| 2 strips | -20 | 41 + 7 |
| 1 box | -1 | 40 + 7 |
| 40 tablets | -40 | 38 + 27 |

The ledger column sums to -64 for these four sales. The real change is -3 -20 -30 -40 = -93 tablets, or about 3.1 boxes.
The ledger sum is not any unit. Per-batch ledger minus batch quantity no longer reconciles, and the running balance of
a batch can go negative (the batch above ends at 57 - 64 = -7 in the ledger while it holds 38 boxes).

What a pharmacist or auditor sees: the stock ledger report and the controlled-drugs register show a balance that does
not match the shelf for any medicine that was ever sold by strip or tablet. Medicines sold only by box are exact (the
invariant test `backend/tests/test_stock_invariants.py` proves it over random operation sequences).

Not affected: batch quantities, sales totals, FEFO, returns of tablets (they restore the right tablets), supplier money.

## Options

**A. Ledger in base units (tablets), with a migration.** Every movement stores tablets. Box movements are multiplied by
tablets per box (`strips_per_box x tablets_per_strip`, 1 for medicines sold only by box). Reports show boxes by dividing.
- Pro: one unit forever, sums are always right, simplest reports.
- Con: rewrites every historical row. The multiplier is the medicine's *current* pack size; if it was edited after old
  movements were written, history is converted with the wrong factor. Irreversible without a backup.

**B. Add a `unit` column and keep history (recommended).** New column `unit` ('box' or 'tablet') on `stock_movements`.
Existing rows are marked by rule: a row whose `reason` ends with "tablets)" is 'tablet', everything else 'box'. New code
writes the unit. Reports and the register convert to one display unit using the unit column.
- Pro: no historical number changes, the migration only adds a column plus a deterministic backfill, easy to reverse
  (drop the column).
- Con: reports must convert on read (one shared helper), and the backfill rule rests on the reason text for old sale rows.
  Return and refund rows need the same rule check (they carry the sale item's unit).

**C. Do nothing, label it.** Keep the mixed column and show a note on the ledger and register that strip/tablet sales
are counted in tablets. Zero risk, but the balance column stays wrong for those medicines, and the controlled register
is a legal document.

## Recommendation

Option B. It keeps every stored number, and the only data change is a new column with a backfill that can be checked
before it is applied.

## Risk to existing data (option B)

- The backfill relies on the reason text of old tablet sales ("(FEFO, N tablets)"). Rows written by other paths
  (returns, refunds, adjustments in tablets, if any) must be listed first; anything ambiguous is left as 'box' and
  reported, not guessed.
- Old rows for medicines whose pack size was edited later keep their original number, which is correct for a
  box/tablet-tagged row. (Option A cannot promise this.)

## Migration plan with dry run

1. Back up the database (the pre-start upgrade already does this on the desktop app).
2. Dry run, read only: a script counts movements per medicine by the proposed unit, lists rows that fit no rule, and for
   each batch prints ledger-in-tablets versus `quantity x tablets_per_box + loose_units`. Zero writes.
3. Review the unmatched list with the owner. Fix the rule, repeat step 2 until the list is empty.
4. Alembic migration adds `unit` (default 'box') and backfills by the agreed rule. Downgrade drops the column.
5. Code starts writing the unit; ledger report, controlled register and CSV exports convert through one helper.
6. After release, the invariant test is extended: per batch, ledger converted to tablets equals batch tablets, for every
   medicine, with tablet sales included.

## Choice to make

1 = Option B (recommended). 2 = Option A. 3 = Option C (label only, no data change).
