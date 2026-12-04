"""A company that pays its claim in cash can name the drawer that took the money.

Revision ID: 0061_claim_settlement_drawer
Revises: 0060_batch_stock_non_negative
Create Date: 2026-12-04

A settlement booked the cash into account 1000 the moment it was recorded, but the drawer knew nothing about it, so
cash handed to a pharmacist and counted at the close came out as a drawer overage: the books then counted the same
money twice and booked phantom income. `claim_settlements` now records the drawer the cash was paid into
(`branch_id`, `shift_id`), and that drawer's expected cash includes it.

Additive and safe on existing data: both columns are nullable, no table is rebuilt, nothing is backfilled, and a row
with NULL in both is a settlement with no drawer (a transfer, a cheque, cash that went to the safe, or anything
recorded before this). Those stay out of every drawer's expected cash, exactly as they were counted when they were
recorded, so a closed shift still reports the figures it was closed on.

Dry run: `alembic upgrade head --sql` prints the two ALTER TABLE statements and the two indexes and touches nothing.
Rollback: `alembic downgrade 0060_batch_stock_non_negative` drops both columns and their indexes; settlements recorded
meanwhile lose their drawer link and read as safe cash, which is the pre-0061 behaviour.
"""
from alembic import op
import sqlalchemy as sa

revision = "0061_claim_settlement_drawer"
down_revision = "0060_batch_stock_non_negative"
branch_labels = None
depends_on = None

TABLE = "claim_settlements"
COLUMNS = ("branch_id", "shift_id")


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}


def _indexes(bind) -> set:
    return {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    have = _columns(bind)
    idx = _indexes(bind)
    for col in COLUMNS:
        if col not in have:
            # plain columns, no foreign key: SQLite cannot add one without rebuilding the table (see 0039/0041)
            op.add_column(TABLE, sa.Column(col, sa.Integer, nullable=True))
        name = f"ix_{TABLE}_{col}"
        if name not in idx:
            op.create_index(name, TABLE, [col])


def downgrade() -> None:
    bind = op.get_bind()
    have = _columns(bind)
    idx = _indexes(bind)
    for col in COLUMNS:
        name = f"ix_{TABLE}_{col}"
        if name in idx:
            op.drop_index(name, table_name=TABLE)
        if col in have:
            with op.batch_alter_table(TABLE) as batch:  # batch: SQLite can only drop a column by rebuilding
                batch.drop_column(col)
