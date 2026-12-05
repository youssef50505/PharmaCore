"""A stock count counts the loose tablets of an opened box.

Revision ID: 0072_count_line_loose_units
Revises: 0069_user_allowance
Create Date: 2026-12-05

A batch whose boxes are all opened holds quantity 0 and loose_units > 0. The count could not see or clear those
tablets: `count_detail`'s uncounted list filtered `quantity > 0`, `scan` stored one number compared against
`quantity`, and `apply` wrote `quantity` alone - so a shelf counted at zero recorded zero variance while the system
kept five tablets, and there was no way through the count to say those five are gone.

The count line now carries the loose tablets beside the boxes, and the stocktake line records them so the variance
report can show what was counted and what changed. Existing rows get 0: a line from before this revision counted
boxes only, which is exactly what 0 extra loose tablets says.

Number: the client lane's 0070_po_line_unit (#1243) and the sales lane's 0071_return_approval_requests (#1257) are
both on main, so this takes 0072 and chains on 0071.
Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade` to the previous revision drops the five columns.
"""
from alembic import op
import sqlalchemy as sa

revision = "0072_count_line_loose_units"
down_revision = "0071_return_approval_requests"
branch_labels = None
depends_on = None

COLUMNS = {
    "stock_count_lines": ("loose_quantity", "system_snapshot_loose"),
    "stocktake_lines": ("system_loose_units", "counted_loose_units", "variance_loose_units"),
}


def _have(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for table, columns in COLUMNS.items():
        if table not in tables:
            continue
        have = _have(bind, table)
        for name in columns:
            if name not in have:
                op.add_column(table, sa.Column(name, sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for table, columns in COLUMNS.items():
        if table not in tables:
            continue
        have = _have(bind, table)
        for name in reversed(columns):
            if name in have:
                op.drop_column(table, name)
