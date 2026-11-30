"""Purchase order approval: approval_status, approved_by, approved_at.

Revision ID: 0031_po_approval
Revises: 0030_sqlite_value_triggers
Create Date: 2026-11-30

Three columns on purchase_orders. approval_status defaults to 'approved' so every existing order is unchanged.
No data is changed or dropped. Rollback: `alembic downgrade 0030_sqlite_value_triggers` drops the columns
(who approved and when is lost). Idempotent: skips columns that already exist.
"""
from alembic import op
import sqlalchemy as sa

revision = "0031_po_approval"
down_revision = "0030_sqlite_value_triggers"
branch_labels = None
depends_on = None


def _cols():
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("purchase_orders")}


def upgrade() -> None:
    have = _cols()
    with op.batch_alter_table("purchase_orders") as b:
        if "approval_status" not in have:
            b.add_column(sa.Column("approval_status", sa.String(20), nullable=False, server_default="approved"))
        if "approved_by" not in have:
            b.add_column(sa.Column("approved_by", sa.Integer, nullable=True))
        if "approved_at" not in have:
            b.add_column(sa.Column("approved_at", sa.DateTime, nullable=True))


def downgrade() -> None:
    have = _cols()
    with op.batch_alter_table("purchase_orders") as b:
        for c in ("approved_at", "approved_by", "approval_status"):
            if c in have:
                b.drop_column(c)
