"""Add opening_balances (what the shop had when the books start, for the ledger and balance sheet).

Revision ID: 0025_opening_balances
Revises: 0024_stocktake_sessions
Create Date: 2026-11-30

New table only, no stored data is changed or dropped. Rollback: `alembic downgrade 0024_stocktake_sessions` drops the table.
Idempotent: the app also creates the table at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0025_opening_balances"
down_revision = "0024_stocktake_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "opening_balances" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "opening_balances",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("as_of", sa.Date, nullable=False),
        sa.Column("account", sa.String(4), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("note", sa.String(255), nullable=True),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=True),
        sa.UniqueConstraint("version", "account", name="uq_opening_balance"),
    )
    op.create_index("ix_opening_balances_version", "opening_balances", ["version"])
    op.create_index("ix_opening_balances_id", "opening_balances", ["id"])


def downgrade() -> None:
    op.drop_table("opening_balances")
