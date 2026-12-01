"""Per-employee insured salary for social insurance (issue 241, phase 2).

Revision ID: 0054_user_insured_salary
Revises: 0053_supplier_name_pair_unique
Create Date: 2026-12-02

users.insured_salary: the monthly salary social insurance is charged on when it differs from the real
salary (owner-entered, owner-visible). NULL = insurance on the real gross, which is exactly how every
existing employee is charged today, so adding the column changes no payroll figure. An explicit 0 opts
the employee out of insurance. Rollback: `alembic downgrade 0053_supplier_name_pair_unique` drops the
column; insurance then falls back to the real gross for everyone.
"""
from alembic import op
import sqlalchemy as sa


revision = "0054_user_insured_salary"
down_revision = "0053_supplier_name_pair_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "insured_salary" not in {c["name"] for c in sa.inspect(bind).get_columns("users")}:
        op.add_column("users", sa.Column("insured_salary", sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "insured_salary" in {c["name"] for c in sa.inspect(bind).get_columns("users")}:
        with op.batch_alter_table("users") as batch:
            batch.drop_column("insured_salary")
