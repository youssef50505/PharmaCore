"""Add payroll_snapshots (the figures frozen when a payroll month is locked).

Revision ID: 0022_payroll_snapshots
Revises: 0021_movement_customer_indexes
Create Date: 2026-11-30

New table only, no stored data is changed or dropped. Months locked before this migration have no snapshot and keep
showing live numbers. Rollback: `alembic downgrade 0021_movement_customer_indexes` drops the table (the locks stay).
Idempotent: the app also creates the table at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0022_payroll_snapshots"
down_revision = "0021_movement_customer_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "payroll_snapshots" in sa.inspect(bind).get_table_names():
        return
    op.create_table(
        "payroll_snapshots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("data", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=True),
        sa.UniqueConstraint("month", "user_id", "version", name="uq_payroll_snapshot"),
    )
    op.create_index("ix_payroll_snapshots_month", "payroll_snapshots", ["month"])
    op.create_index("ix_payroll_snapshots_id", "payroll_snapshots", ["id"])


def downgrade() -> None:
    op.drop_table("payroll_snapshots")
