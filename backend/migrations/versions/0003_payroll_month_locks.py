"""Add payroll_month_locks.

Revision ID: 0003_payroll_month_locks
Revises: 0002_widen_users_weekly_off
Create Date: 2026-11-27

New table only, no stored data is changed. Rollback: `alembic downgrade 0002_widen_users_weekly_off`
drops the table (locks are lost, bonuses stay editable again). The app also creates the table at
startup (create_all), so an existing database needs no manual step.
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_payroll_month_locks"
down_revision = "0002_widen_users_weekly_off"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "payroll_month_locks" in sa.inspect(bind).get_table_names():
        return  # create_all already made it
    op.create_table(
        "payroll_month_locks",
        sa.Column("month", sa.String(7), primary_key=True),
        sa.Column("locked_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("locked_at", sa.DateTime, nullable=True),
        sa.Column("note", sa.String(255), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("payroll_month_locks")
