"""The employer's own social insurance share is a monthly accrual, not a payment-time cost.

Revision ID: 0074_employer_insurance
Revises: 0073_payroll_books_columns
Create Date: 2026-12-05

Owner decision on #1317: the obligation is born with the pay, so it is booked when the month is run, not when the
pharmacy pays the insurance authority. Two columns:

users.insurance_employer_pct: this employee's employer-share percentage, owner-set on the staff record. NULL means "use
the payroll_insurance_employer_pct setting" (the default the owner enters once), so every existing employee keeps the
behaviour he has today.
payroll_payments.employer_insurance: the employer share this payment accrues, filled by the run from the frozen sheet.
NULL on every payment made before this revision: nothing is posted for those, so no recorded month and no closed month
moves.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0073_payroll_books_columns` drops both columns and leaves every row as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0074_employer_insurance"
down_revision = "0073_payroll_books_columns"
branch_labels = None
depends_on = None


def _have(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "users" in tables and "insurance_employer_pct" not in _have(bind, "users"):
        op.add_column("users", sa.Column("insurance_employer_pct", sa.Numeric(5, 2), nullable=True))
    if "payroll_payments" in tables and "employer_insurance" not in _have(bind, "payroll_payments"):
        op.add_column("payroll_payments", sa.Column("employer_insurance", sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "payroll_payments" in tables and "employer_insurance" in _have(bind, "payroll_payments"):
        op.drop_column("payroll_payments", "employer_insurance")
    if "users" in tables and "insurance_employer_pct" in _have(bind, "users"):
        op.drop_column("users", "insurance_employer_pct")
