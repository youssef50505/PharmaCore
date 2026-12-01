"""Index the delivery queue lookup: sales(branch_id, order_type, delivery_status).

Revision ID: 0045_delivery_queue_index
Revises: 0044_delivery_cash
Create Date: 2026-12-01

The delivery queue asks for one branch's open delivery orders, refreshed after every action the driver or the
staff takes. Without this index SQLite and PostgreSQL look at every sale the branch ever made and throw away the
pickups and the closed orders. Measured on a scratch SQLite database (`scripts/perf_delivery_queue.py`):
200,000 sales in one branch with 500 open deliveries went from 140 ms to 113 ms per queue load; the query stops
reading the branch's 199,500 other invoices.

Additive and idempotent: the index is created only if it is missing, so a database that already got it from
create_all is untouched. Nothing is deleted or recomputed. Rollback: `alembic downgrade 0044_delivery_cash`
drops the index.
"""
from alembic import op

revision = "0047_delivery_queue_index"
down_revision = "0046_transfers_in_transit_index"
branch_labels = None
depends_on = None

NAME = "ix_sales_branch_order_type_delivery_status"
COLUMNS = "branch_id, order_type, delivery_status"


def upgrade() -> None:
    op.execute(f"CREATE INDEX IF NOT EXISTS {NAME} ON sales ({COLUMNS})")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {NAME}")
