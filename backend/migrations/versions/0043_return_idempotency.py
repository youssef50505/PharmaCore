"""A retried return is not a second refund.

Revision ID: 0043_return_idempotency
Revises: 0042_stock_count_approval
Create Date: 2026-11-30

Sales and customer debt payments already take an idempotency key, so a submit retried after a dropped connection
replays the first answer instead of doing the work twice. Returns had none: a double-click or a retried request
refunded the same units twice (each return was valid on its own, so the remaining-quantity check never caught it)
and paid the money out of the drawer twice.

`sale_returns.idempotency_key` is that key, unique and empty on every row written before this. Nothing is deleted
or recomputed. Rollback: `alembic downgrade 0042_stock_count_approval` drops the index and the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0043_return_idempotency"
down_revision = "0042_stock_count_approval"
branch_labels = None
depends_on = None

TABLE = "sale_returns"
INDEX = f"ix_{TABLE}_idempotency_key"


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}


def _indexes(bind) -> set:
    return {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if "idempotency_key" not in _columns(bind):
        op.add_column(TABLE, sa.Column("idempotency_key", sa.String(120), nullable=True))
    if INDEX not in _indexes(bind):
        op.create_index(INDEX, TABLE, ["idempotency_key"], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    if INDEX in _indexes(bind):
        op.drop_index(INDEX, table_name=TABLE)
    if "idempotency_key" in _columns(bind):
        with op.batch_alter_table(TABLE) as batch:  # batch: SQLite can only drop a column by rebuilding
            batch.drop_column("idempotency_key")
