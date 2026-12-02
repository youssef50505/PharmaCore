"""Optional per-customer credit limit (area 4: opt-in credit control).

Revision ID: 0056_customer_credit_limit
Revises: 0055_po_tax_amount
Create Date: 2026-12-02

customers.credit_limit: the most credit debt a customer may carry. NULL (the default for every
existing and new customer) means unlimited - nothing changes for any customer until the owner sets
a number, and only the owner can set one. When set, a credit sale whose unpaid part would push the
customer's debt_balance over the limit is refused (400 credit_limit_exceeded). Cash, card, wallet and
fully paid sales are never affected. Rollback: `alembic downgrade 0055_po_tax_amount` drops the
column; credit sales are then unlimited again.
"""
from alembic import op
import sqlalchemy as sa


revision = "0056_customer_credit_limit"
down_revision = "0055_po_tax_amount"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "credit_limit" not in {c["name"] for c in sa.inspect(bind).get_columns("customers")}:
        op.add_column("customers", sa.Column("credit_limit", sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "credit_limit" in {c["name"] for c in sa.inspect(bind).get_columns("customers")}:
        with op.batch_alter_table("customers") as batch:
            batch.drop_column("credit_limit")
