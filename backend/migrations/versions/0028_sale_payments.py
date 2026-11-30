"""Add sale_payments (one tender leg per row, for split-tender sales).

Revision ID: 0028_sale_payments
Revises: 0027_payroll_payments
Create Date: 2026-11-30

New table only: no stored data is changed or dropped. Sales recorded before this migration have no
payment rows; every read path falls back to the sale's payment_method for them. New single-tender
sales write one row so new reads can use a uniform shape. Rollback:
`alembic downgrade 0027_payroll_payments` drops the table. Idempotent: the app also creates the
table at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0028_sale_payments"
down_revision = "0027_payroll_payments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if "sale_payments" not in names:
        op.create_table(
            "sale_payments",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("sale_id", sa.Integer, sa.ForeignKey("sales.id", ondelete="CASCADE"), nullable=False),
            sa.Column("method", sa.String(40), nullable=False),
            sa.Column("amount", sa.Numeric(14, 2), nullable=False),
            sa.Column("created_at", sa.DateTime, nullable=True),
        )
        op.create_index("ix_sale_payments_id", "sale_payments", ["id"])
        op.create_index("ix_sale_payments_sale_id", "sale_payments", ["sale_id"])


def downgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if "sale_payments" in names:
        op.drop_index("ix_sale_payments_sale_id", table_name="sale_payments")
        op.drop_index("ix_sale_payments_id", table_name="sale_payments")
        op.drop_table("sale_payments")
