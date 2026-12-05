"""A reopened drawer keeps the figures it was counted at.

Revision ID: 0067_reopened_figures
Revises: 0066_sale_item_pack_snapshot
Create Date: 2026-12-05

Reopening a drawer wipes the shift's expected/counted/difference, because the drawer is about to be counted again.
The day sheet reads those columns, so a day with a drawer that was counted ten short and then opened again rendered
it as a drawer that was never counted: expected 130.00, counted -, difference -, and a day variance of 0.00. The
count and the variance are now copied to their own columns on reopen and left there for the day the owner reviews.

Existing rows get NULL: a shift reopened before this revision has no preserved figures, and the day shows it exactly
as it did before (a drawer open again, no settled count).

Number: main's head is 0066; this takes 0067 and is re-pointed behind 0067_ledger_base_units as 0068 the moment that lands, since the ledger branch is still red and stacking on it would only inherit its failures.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0066_sale_item_pack_snapshot` drops the three columns.
"""
from alembic import op
import sqlalchemy as sa

revision = "0067_reopened_figures"
down_revision = "0066_sale_item_pack_snapshot"
branch_labels = None
depends_on = None

COLUMNS = ("last_closed_expected_cash", "last_closed_counted_cash", "last_closed_difference")


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("shifts")}


def upgrade() -> None:
    bind = op.get_bind()
    if "shifts" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    for name in COLUMNS:
        if name not in have:
            op.add_column("shifts", sa.Column(name, sa.Numeric(14, 2, asdecimal=False), nullable=True))  # Money


def downgrade() -> None:
    bind = op.get_bind()
    if "shifts" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    for name in COLUMNS:
        if name in have:
            # plain DROP COLUMN: a batch rebuild of shifts reflects the whole schema and trips over the unrelated
            # tables other revisions rebuilt (see 0064 for the same choice)
            op.drop_column("shifts", name)
