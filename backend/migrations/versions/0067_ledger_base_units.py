"""The stock ledger counts in the smallest sellable unit.

`stock_movements.quantity_change` had no unit: a box sale wrote boxes and a strip or tablet sale wrote tablets into
the same column of the same batch, so for any medicine ever sold by strip or tablet the ledger sum was in no unit at
all and never reconciled with the batch (whole boxes plus loose tablets). Every stored quantity now counts tablets,
the smallest sellable unit, and `units_per_box` records what one box meant when the row was posted so a later
pack-size edit cannot reinterpret history.

The backfill multiplies the rows that were posted in boxes by the medicine's current tablets-per-box and leaves the
rows that were already in tablets alone. Which is which is decided by movement type and the reason text the writing
code used at the time:

* purchase, transfer_in, transfer_out, adjustment_in, adjustment_out, damage and stocktake rows were posted in boxes.
* sale, refund, disposal and return_supplier rows were posted in tablets when the reason says so ("3 tablets",
  "27 loose tablets") and in boxes otherwise. A whole-sale refund of a tablet sale carries no marker; on such a row
  the number is left as it is (it was already tablets), which is what the sale it mirrors was.

`backend/scripts/ledger_base_units_dry_run.py` reports, before anything is written, every batch whose ledger does not
reconcile after this rule, so an install can be checked first. Downgrade divides the converted rows back.
"""
from alembic import op
import sqlalchemy as sa

revision = "0067_ledger_base_units"
down_revision = "0066_user_allowance"
branch_labels = None
depends_on = None

BOX_TYPES = ("purchase", "transfer_in", "transfer_out", "adjustment_in", "adjustment_out", "damage", "stocktake")
UNIT_TYPES = ("sale", "refund", "disposal", "return_supplier")


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "stock_movements" not in set(sa.inspect(bind).get_table_names()):
        return
    if "units_per_box" not in _columns(bind, "stock_movements"):
        op.add_column("stock_movements", sa.Column("units_per_box", sa.Integer, nullable=True))
    # one stamp per medicine: what one box means today, which is the factor this migration converts with
    bind.execute(sa.text("""
        UPDATE stock_movements SET units_per_box = COALESCE((
            SELECT MAX(1, COALESCE(m.strips_per_box, 1)) * MAX(1, COALESCE(m.tablets_per_strip, 1))
            FROM medicines m WHERE m.id = stock_movements.medicine_id), 1)
        WHERE units_per_box IS NULL
    """))
    # a row already counted in tablets keeps its number; every other row was posted in boxes
    bind.execute(sa.text("""
        UPDATE stock_movements
        SET quantity_change = quantity_change * units_per_box
        WHERE units_per_box > 1
          AND (movement_type IN :box_types
               OR (movement_type IN :unit_types AND LOWER(COALESCE(reason, '')) NOT LIKE '%tablet%'))
    """.replace(":box_types", str(tuple(BOX_TYPES))).replace(":unit_types", str(tuple(UNIT_TYPES)))))


def downgrade() -> None:
    bind = op.get_bind()
    if "stock_movements" not in set(sa.inspect(bind).get_table_names()):
        return
    if "units_per_box" not in _columns(bind, "stock_movements"):
        return
    bind.execute(sa.text("""
        UPDATE stock_movements
        SET quantity_change = quantity_change / units_per_box
        WHERE units_per_box > 1
          AND (movement_type IN :box_types
               OR (movement_type IN :unit_types AND LOWER(COALESCE(reason, '')) NOT LIKE '%tablet%'))
    """.replace(":box_types", str(tuple(BOX_TYPES))).replace(":unit_types", str(tuple(UNIT_TYPES)))))
    op.drop_column("stock_movements", "units_per_box")
