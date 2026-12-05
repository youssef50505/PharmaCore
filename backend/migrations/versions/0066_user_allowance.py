"""Employees carry a fixed monthly allowance.

Revision ID: 0066_user_allowance
Revises: 0064_recall_loose_units
Create Date: 2026-12-05

Payroll had no allowance concept: Egyptian payroll needs بدلات, and an allowance is part of the gross, never deducted.
It lives on the employee next to the salary. Existing employees start at 0, so no recorded payroll and no net moves;
a month locked before the column existed keeps its own numbers because the payroll snapshot stores the whole report
row as JSON and is never rewritten. Rollback: `alembic downgrade 0064_recall_loose_units` drops the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0066_user_allowance"
down_revision = "0064_recall_loose_units"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "users" not in set(sa.inspect(bind).get_table_names()):
        return
    if "allowance" in _columns(bind, "users"):
        return
    op.add_column("users", sa.Column("allowance", sa.Numeric(14, 2), nullable=True, server_default="0"))


def downgrade() -> None:
    bind = op.get_bind()
    if "users" in set(sa.inspect(bind).get_table_names()) and "allowance" in _columns(bind, "users"):
        op.drop_column("users", "allowance")
