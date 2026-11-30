"""Drawer expenses: a cash expense and a cash supplier payment belong to the drawer they came out of.

Revision ID: 0040_drawer_expenses
Revises: 0039_registers
Create Date: 2026-11-30

0039 gave every sale, return and customer payment a drawer (`shift_id`). This finishes the job for the money
that leaves the drawer: a cash expense (including the drawer cash-outs) and a cash supplier payment now record
which drawer paid them, so a branch with two drawers open at once never counts the same expense twice.

Rows written before this stay NULL and keep being counted by branch and time window, exactly as they were when
their shift was closed. Nothing is deleted or recomputed. Rollback: `alembic downgrade 0039_registers` drops
the two columns and their indexes.
"""
from alembic import op
import sqlalchemy as sa

revision = "0040_drawer_expenses"
down_revision = "0039_registers"
branch_labels = None
depends_on = None

TABLES = ("expenses", "supplier_payments")


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _indexes(bind, table: str) -> set:
    return {i["name"] for i in sa.inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if "shift_id" not in _columns(bind, table):
            # plain column, no FK: SQLite cannot add a foreign key without rebuilding the table (see 0039)
            op.add_column(table, sa.Column("shift_id", sa.Integer, nullable=True))
            op.create_index(f"ix_{table}_shift_id", table, ["shift_id"])


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if "shift_id" in _columns(bind, table):
            if f"ix_{table}_shift_id" in _indexes(bind, table):
                op.drop_index(f"ix_{table}_shift_id", table_name=table)
            with op.batch_alter_table(table) as batch:  # batch: SQLite can only drop a column by rebuilding
                batch.drop_column("shift_id")
