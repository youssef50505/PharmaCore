"""Covering index for the stock ledger report: stock_movements(branch_id, medicine_id, created_at, movement_type, quantity_change).

Revision ID: 0048_stock_ledger_covering_index
Revises: 0046_transfers_in_transit_index
Create Date: 2026-12-01

The ledger sums quantity_change per medicine over a branch's whole movement history (opening needs everything
before the period). With only single-column indexes it read the table rows. Measured on 1M movements in SQLite
(3 branches, 20k medicines): 0.46 s with a temp b-tree for the group by, 0.04 s after the index, which answers the
query from the index alone (SEARCH ... USING COVERING INDEX (branch_id=?)), about 10x. No data changes.
Rollback: drop the index. Idempotent: skips the index when it already exists.
"""
from alembic import op
import sqlalchemy as sa

revision = "0048_stock_ledger_covering_index"
down_revision = "0046_transfers_in_transit_index"
branch_labels = None
depends_on = None

TABLE = "stock_movements"
INDEX = "ix_stock_movements_ledger"
COLUMNS = ["branch_id", "medicine_id", "created_at", "movement_type", "quantity_change"]


def upgrade() -> None:
    bind = op.get_bind()
    if INDEX in {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}:
        return
    op.create_index(INDEX, TABLE, COLUMNS)


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
