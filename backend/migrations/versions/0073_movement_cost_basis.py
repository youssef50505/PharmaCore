"""A stock movement's cost says what it is per: the box price plus the tablet cost.

Revision ID: 0073_movement_cost_basis
Revises: 0072_count_line_loose_units
Create Date: 2026-12-05

quantity_change is in tablets (the base-unit migration), but unit_cost was written per box by most writers and per
tablet by two of them - a strip or tablet sale, and the loose-tablet leg of a disposal or a supplier return - so the
same column meant two things and any report that multiplied the two was 30x out.

This adds unit_cost_per_tablet (that number) and cost_basis ('box' where the row's cost is known to be per box, NULL
where it cannot be established), and normalizes history: every row whose basis can be read from its own data is put on
one basis, the box price. The basis is read by comparing the stored number with the batch's actual box price - whichever
reading is closer is the one it was written with - which is evidence from the row, not a guess. Rows with no pack stamp
(units_per_box NULL, from before the base-unit migration) or no batch keep cost_basis NULL and are left untouched.

Idempotent: columns that exist are left alone, and only rows with a NULL unit_cost_per_tablet are normalized.
Rollback: `alembic downgrade 0072_count_line_loose_units` drops the two columns.
"""
from decimal import Decimal

from alembic import op
import sqlalchemy as sa

revision = "0073_movement_cost_basis"
down_revision = "0072_count_line_loose_units"
branch_labels = None
depends_on = None

PRICE = sa.Numeric(14, 4)


def _have(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("stock_movements")}


def upgrade() -> None:
    bind = op.get_bind()
    have = _have(bind)
    if "unit_cost_per_tablet" not in have:
        op.add_column("stock_movements", sa.Column("unit_cost_per_tablet", PRICE, nullable=True))
    if "cost_basis" not in have:
        op.add_column("stock_movements", sa.Column("cost_basis", sa.String(8), nullable=True))

    rows = bind.execute(sa.text("""
        SELECT sm.id, sm.unit_cost, sm.units_per_box, mb.purchase_price
        FROM stock_movements sm JOIN medicine_batches mb ON mb.id = sm.batch_id
        WHERE sm.unit_cost_per_tablet IS NULL AND sm.units_per_box IS NOT NULL AND sm.unit_cost IS NOT NULL
    """)).fetchall()
    updates = []
    for row_id, unit_cost, pack, batch_price in rows:
        cost = Decimal(str(unit_cost))
        pack = int(pack or 1)
        if pack <= 1:
            updates.append({"i": row_id, "c": float(cost), "t": float(cost)})
            continue
        if batch_price is None:  # nothing to compare against: keep the number, say the basis is unknown
            continue
        price = Decimal(str(batch_price))
        # the reading that lands closer to the batch's real box price is the one this row was written with
        # bound as floats: SQLite refuses to bind a Decimal, and this UPDATE used to abort the whole upgrade there
        if abs(cost - price) <= abs(cost * pack - price):
            updates.append({"i": row_id, "c": float(cost), "t": float((cost / pack).quantize(Decimal("0.0001")))})
        else:  # it was written per tablet: lift the box price, keep the tablet cost
            updates.append({"i": row_id, "c": float((cost * pack).quantize(Decimal("0.0001"))),
                            "t": float(cost.quantize(Decimal("0.0001")))})
    if updates:
        bind.execute(sa.text("""
            UPDATE stock_movements
            SET unit_cost = :c, unit_cost_per_tablet = :t, cost_basis = 'box'
            WHERE id = :i
        """), updates)


def downgrade() -> None:
    bind = op.get_bind()
    have = _have(bind)
    if "cost_basis" in have:
        op.drop_column("stock_movements", "cost_basis")
    if "unit_cost_per_tablet" in have:
        op.drop_column("stock_movements", "unit_cost_per_tablet")
