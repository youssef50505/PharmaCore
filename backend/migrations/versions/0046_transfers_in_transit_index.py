"""Index for the in-transit transfers list: stock_transfers(status, created_at, id).

Revision ID: 0046_transfers_in_transit_index
Revises: 0045_batch_active_unique
Create Date: 2026-12-01

The transfers page lists `status = 'in_transit'` ordered by `created_at DESC, id DESC`. Neither column had an
index, so every page load scanned the whole stock_transfers table - every transfer the pharmacy ever made, the
overwhelming majority of them completed or cancelled - and sorted it in a temporary b-tree. Measured on 20,050
rows (50 in transit): EXPLAIN QUERY PLAN showed `SCAN stock_transfers` + `USE TEMP B-TREE FOR ORDER BY`; after
the index it is `SEARCH ... USING COVERING INDEX (status=?)`, and the raw query dropped from ~0.67 ms to ~0.04 ms
(about 17x, and it stops growing with transfer history).

No data changes. Rollback: `alembic downgrade 0045_batch_active_unique` drops the index. Idempotent: skips the
index when it already exists.
"""
from alembic import op
import sqlalchemy as sa

revision = "0046_transfers_in_transit_index"
down_revision = "0045_batch_active_unique"
branch_labels = None
depends_on = None

TABLE = "stock_transfers"
INDEX = "ix_transfers_status_created"


def _index_names(bind) -> set:
    return {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if INDEX in _index_names(bind):
        return
    op.create_index(INDEX, TABLE, ["status", "created_at", "id"])


def downgrade() -> None:
    bind = op.get_bind()
    if INDEX in _index_names(bind):
        op.drop_index(INDEX, table_name=TABLE)
