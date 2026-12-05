"""The stock ledger counts in the smallest sellable unit.

Revision ID: 0067_ledger_base_units
Revises: 0066_sale_item_pack_snapshot

`stock_movements.quantity_change` had no unit: a box sale wrote boxes and a strip or tablet sale wrote tablets into
the same column of the same batch, so for any medicine ever sold by strip or tablet the ledger sum was in no unit at
all and never reconciled with the batch (whole boxes plus loose tablets). Every stored quantity now counts tablets,
the smallest sellable unit, and `units_per_box` records what one box meant when the row was posted so a later
pack-size edit cannot reinterpret history.

Every existing row is classified by `classify()` below, which the read-only dry run
(`backend/scripts/ledger_base_units_dry_run.py`) imports, so the dry run and the upgrade can never disagree:

* purchase, transfer_in, transfer_out, adjustment_in, adjustment_out, damage and stocktake rows were posted in boxes.
* a sale row was posted in tablets when its reason names tablets ("FEFO, 3 tablets") and in boxes otherwise.
* disposal and return_supplier rows: the loose-tablet row says "(N loose tablets)" and is already tablets; the box
  row may say "(+N loose tablets)" and is boxes. Any other reason that names tablets is user text and is NOT guessed.
* refund rows carry no unit marker in their reason, so the reason is never read. The unit comes from the sale item
  (whole-sale refund, reference REFUND) or from the return item and the sale item it returns (reference RETURN): a
  row was posted in boxes only when that unit is a box, and in tablets otherwise. A refund that cannot be tied to
  exactly one unit (mixed units for the medicine on one sale or return, no matching item) is not guessed.
* a row the rule cannot classify keeps its stored number and keeps units_per_box NULL, which means "legacy, not
  converted". The upgrade logs their ids; the dry run lists them before anything is written.

A box counts as many tablets as the pack the sale line was sold under (recorded by 0066), else the medicine's current
pack. A medicine with one unit per box needs no conversion and is stamped 1. Downgrade divides the converted rows back.
"""
import logging

from alembic import op
import sqlalchemy as sa

revision = "0067_ledger_base_units"
down_revision = "0066_sale_item_pack_snapshot"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.runtime.migration")

BOX_TYPES = ("purchase", "transfer_in", "transfer_out", "adjustment_in", "adjustment_out", "damage", "stocktake")
UNIT_TYPES = ("disposal", "return_supplier")


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _unit_map(bind, sql: str) -> dict:
    """{key: set of units} for the refund joins."""
    out: dict = {}
    for key1, key2, unit in bind.execute(sa.text(sql)):
        out.setdefault((key1, key2), set()).add(unit or "box")
    return out


def classify(bind, only_unstamped: bool = True):
    """[(movement id, factor or None, rule, upb)] for every ledger row. factor is what the stored number is multiplied
    by to count tablets (1 = already tablets); None = cannot be classified, not guessed."""
    sale_units = _unit_map(bind, "SELECT sale_id, medicine_id, unit FROM sale_items")
    ret_units = _unit_map(bind, "SELECT r.return_id, r.medicine_id, "
                                "CASE WHEN r.unit = 'box' AND COALESCE(s.unit, 'box') = 'box' THEN 'box' "
                                "WHEN r.sale_item_id IS NULL AND r.unit = 'box' THEN 'box' "
                                "WHEN r.sale_item_id IS NULL AND r.unit NOT IN ('box', 'tablet') THEN 'unknown' "
                                "ELSE 'tablet' END "
                                "FROM sale_return_items r LEFT JOIN sale_items s ON s.id = r.sale_item_id")
    stamped = "units_per_box" in _columns(bind, "stock_movements")  # the dry run reads a database still on 0066
    # what a box meant on the sale line (0066 records it); 0 = not recorded, the medicine's current pack stands
    line_pack = _unit_map(bind, "SELECT sale_id, medicine_id, tablets_per_box FROM sale_items WHERE tablets_per_box > 0")
    ret_pack = _unit_map(bind, "SELECT r.return_id, r.medicine_id, s.tablets_per_box FROM sale_return_items r "
                               "JOIN sale_items s ON s.id = r.sale_item_id WHERE s.tablets_per_box > 0")
    where = "WHERE m.units_per_box IS NULL" if (only_unstamped and stamped) else ""
    stamp = "m.units_per_box" if stamped else "NULL"
    rows = bind.execute(sa.text(
        "SELECT m.id, m.movement_type, COALESCE(m.reason, ''), m.reference_type, m.reference_id, m.medicine_id, "
        "COALESCE(" + stamp + ", (SELECT (CASE WHEN COALESCE(d.strips_per_box, 1) > 1 THEN d.strips_per_box ELSE 1 END) "
        "* (CASE WHEN COALESCE(d.tablets_per_strip, 1) > 1 THEN d.tablets_per_strip ELSE 1 END) "
        "FROM medicines d WHERE d.id = m.medicine_id), 1) FROM stock_movements m " + where + " ORDER BY m.id")).fetchall()
    out = []
    for mid, mtype, reason, rtype, rid, med_id, upb in rows:
        r = reason.lower()
        upb = int(upb or 1)
        if rtype in ("SALE", "REFUND"):
            packs = line_pack.get((rid, med_id), set())
        elif rtype == "RETURN":
            packs = ret_pack.get((rid, med_id), set())
        else:
            packs = set()
        if len(packs) == 1:  # the pack the line was sold under beats today's catalogue
            upb = int(next(iter(packs)))
        if upb <= 1:
            out.append((mid, 1, "single unit per box", upb))
        elif mtype in BOX_TYPES:
            out.append((mid, upb, "box-type movement", upb))
        elif mtype == "sale":
            out.append((mid, 1 if "tablet" in r else upb, "sale: reason names tablets" if "tablet" in r else "sale: boxes", upb))
        elif mtype in UNIT_TYPES:
            if r.endswith("loose tablets)") and "(+" not in r:
                out.append((mid, 1, "loose-tablet row", upb))
            elif "tablet" in r and "(+" not in r:
                out.append((mid, None, f"{mtype}: reason names tablets in user text", upb))
            else:
                out.append((mid, upb, f"{mtype}: boxes", upb))
        elif mtype == "refund":
            if rtype == "REFUND":
                units = sale_units.get((rid, med_id), set())
                key = "refund of whole sale, sale item unit"
            elif rtype == "RETURN":
                units = ret_units.get((rid, med_id), set())
                key = "return, return item unit"
            else:
                units, key = set(), "refund with no sale or return reference"
            if len(units) == 1 and "unknown" not in units:
                u = next(iter(units))
                out.append((mid, upb if u == "box" else 1, f"{key} = {u}", upb))
            else:
                out.append((mid, None, f"{key}: {'mixed ' + '/'.join(sorted(units)) if units else 'no matching item'}", upb))
        else:
            out.append((mid, None, f"movement type '{mtype}' has no rule", upb))
    return out


def _apply(bind, rows, forward: bool) -> list:
    unresolved = []
    for mid, factor, _rule, upb in rows:
        if factor is None:
            unresolved.append(mid)
            continue
        if forward:
            bind.execute(sa.text("UPDATE stock_movements SET quantity_change = quantity_change * :f, units_per_box = :u WHERE id = :i"),
                         {"f": factor, "u": upb, "i": mid})
        elif factor > 1:
            bind.execute(sa.text("UPDATE stock_movements SET quantity_change = quantity_change / :f WHERE id = :i AND quantity_change % :f = 0"),
                         {"f": factor, "i": mid})
    return unresolved


def upgrade() -> None:
    bind = op.get_bind()
    if "stock_movements" not in set(sa.inspect(bind).get_table_names()):
        return
    if "units_per_box" not in _columns(bind, "stock_movements"):
        op.add_column("stock_movements", sa.Column("units_per_box", sa.Integer, nullable=True))
    unresolved = _apply(bind, classify(bind), forward=True)
    if unresolved:
        log.warning("ledger_base_units: %d movement rows could not be classified and keep their stored number with "
                    "units_per_box NULL: ids %s", len(unresolved), unresolved[:200])


def downgrade() -> None:
    bind = op.get_bind()
    if "stock_movements" not in set(sa.inspect(bind).get_table_names()):
        return
    if "units_per_box" not in _columns(bind, "stock_movements"):
        return
    _apply(bind, classify(bind, only_unstamped=False), forward=False)
    op.drop_column("stock_movements", "units_per_box")
