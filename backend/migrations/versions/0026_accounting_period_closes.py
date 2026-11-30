"""Add accounting_period_closes (months the owner closed: expenses in them are frozen, figures kept).

Revision ID: 0026_accounting_period_closes
Revises: 0025_opening_balances
Create Date: 2026-11-30

New table only, no stored data is changed or dropped. Rollback: `alembic downgrade 0025_opening_balances` drops the table.
Idempotent: the app also creates the table at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0026_accounting_period_closes"
down_revision = "0025_opening_balances"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "accounting_period_closes" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "accounting_period_closes",
        sa.Column("month", sa.String(7), primary_key=True),
        sa.Column("closed_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("closed_at", sa.DateTime, nullable=True),
        sa.Column("note", sa.String(255), nullable=True),
        sa.Column("summary", sa.Text, nullable=True),
    )


def downgrade() -> None:
    op.drop_table("accounting_period_closes")
