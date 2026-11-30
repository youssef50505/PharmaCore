"""Owner approval for stock counts with a large variance: new columns on stock_counts.

Revision ID: 0042_stock_count_approval
Revises: 0041_sale_refund_shift
Create Date: 2026-11-30

Adds nullable columns only (variance_gross_value, approval_reason, reviewed_by, reviewed_at, review_note). Existing
rows are untouched. Rollback: `alembic downgrade 0041_sale_refund_shift` drops the columns. Idempotent.
"""
from alembic import op
import sqlalchemy as sa

revision = "0042_stock_count_approval"
down_revision = "0041_sale_refund_shift"
branch_labels = None
depends_on = None

_COLUMNS = [
    ("variance_gross_value", sa.Numeric(14, 2)),
    ("approval_reason", sa.String(20)),
    ("reviewed_by", sa.Integer),
    ("reviewed_at", sa.DateTime),
    ("review_note", sa.String(255)),
]


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("stock_counts")}
    for name, typ in _COLUMNS:
        if name not in have:
            op.add_column("stock_counts", sa.Column(name, typ, nullable=True))


def downgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("stock_counts")}
    with op.batch_alter_table("stock_counts") as batch:
        for name, _ in _COLUMNS:
            if name in have:
                batch.drop_column(name)
