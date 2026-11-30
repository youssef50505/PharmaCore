"""Customer debt payments: customer_payments (money a customer paid toward their credit debt).

Revision ID: 0037_customer_payments
Revises: 0036_insurance_accounts
Create Date: 2026-11-30

Additive only: one new table. Rollback: `alembic downgrade 0036_insurance_accounts` drops it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0037_customer_payments"
down_revision = "0036_insurance_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "customer_payments" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "customer_payments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("customer_id", sa.Integer, sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("method", sa.String(40), nullable=False, server_default="cash"),
        sa.Column("note", sa.String(255)),
        sa.Column("idempotency_key", sa.String(120), unique=True),
        sa.Column("created_at", sa.DateTime),
    )
    op.create_index("ix_customer_payments_id", "customer_payments", ["id"])
    op.create_index("ix_customer_payments_customer_id", "customer_payments", ["customer_id"])
    op.create_index("ix_customer_payments_branch_id", "customer_payments", ["branch_id"])
    op.create_index("ix_customer_payments_created_at", "customer_payments", ["created_at"])


def downgrade() -> None:
    op.drop_table("customer_payments")
