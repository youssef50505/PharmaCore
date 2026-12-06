"""A pending return request can be against an invoice.

Revision ID: 0082_return_request_sale
Revises: 0081_customer_write_offs
Create Date: 2026-12-06

`return_approval_requests` held only invoice-less returns. The owner's return limit now also holds a return against an
invoice, so the request carries the invoice id (`sale_id`, NULL for an invoice-less one) and `total` is what leaves the
drawer. Existing rows are all invoice-less and keep NULL.

Idempotent: an existing column or index is left alone.
Rollback: `alembic downgrade 0081_customer_write_offs` drops the index and the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0082_return_request_sale"
down_revision = "0081_customer_write_offs"
branch_labels = None
depends_on = None

TABLE, COLUMN, INDEX = "return_approval_requests", "sale_id", "ix_return_approval_requests_sale_id"


def upgrade() -> None:
    bind = op.get_bind()
    if COLUMN not in {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}:
        with op.batch_alter_table(TABLE) as batch:
            batch.add_column(sa.Column(COLUMN, sa.Integer(), sa.ForeignKey("sales.id", name="fk_return_approval_requests_sale_id"), nullable=True))
    if INDEX not in {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}:
        op.create_index(INDEX, TABLE, [COLUMN])


def downgrade() -> None:
    bind = op.get_bind()
    if INDEX in {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}:
        op.drop_index(INDEX, table_name=TABLE)
    if COLUMN in {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}:
        with op.batch_alter_table(TABLE) as batch:
            batch.drop_column(COLUMN)
