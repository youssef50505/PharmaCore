"""A customer's debt can be written off, with a document behind it (issue #1484).

Before this, the only way to clear a balance the shop would never collect was to hand-edit `customers.debt_balance`
from the customer screen. That moved the card and nothing else: no ledger entry, no expense, no statement line, so the
balance lost the movements that explained it, 1100 kept carrying a receivable that will never arrive, and the profit
never carried the loss. This table is the missing document: how much, why, who gave up on it and when.

Not branch-scoped on purpose: a customer belongs to the pharmacy, not to a branch, and the decision is the owner's.

Idempotent: an existing table is left alone.
Rollback: `alembic downgrade 0080_customer_phone_key` drops the table.
"""
from alembic import op
import sqlalchemy as sa

revision = "0081_customer_write_offs"
down_revision = "0080_customer_phone_key"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "customer_write_offs" in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        "customer_write_offs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("customer_id", sa.Integer(), sa.ForeignKey("customers.id"), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2, asdecimal=False), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("written_off_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_customer_write_offs_id", "customer_write_offs", ["id"])
    op.create_index("ix_customer_write_offs_customer_id", "customer_write_offs", ["customer_id"])
    op.create_index("ix_customer_write_offs_created_at", "customer_write_offs", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "customer_write_offs" not in set(sa.inspect(bind).get_table_names()):
        return
    op.drop_table("customer_write_offs")
