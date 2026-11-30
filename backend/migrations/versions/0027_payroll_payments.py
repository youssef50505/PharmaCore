"""Add payroll_payments (what a payroll run paid each employee for a locked month).

Revision ID: 0027_payroll_payments
Revises: 0026_accounting_period_closes
Create Date: 2026-11-30

New table only, no stored data is changed or dropped. Rollback: `alembic downgrade 0026_accounting_period_closes` drops the
table (the salaries expenses it created stay, they are ordinary expenses). Idempotent: the app also creates it at startup.
"""
from alembic import op
import sqlalchemy as sa

revision = "0027_payroll_payments"
down_revision = "0026_accounting_period_closes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "payroll_payments" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "payroll_payments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("payment_method", sa.String(40), nullable=True),
        sa.Column("expense_id", sa.Integer, sa.ForeignKey("expenses.id"), nullable=True),
        sa.Column("paid_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("paid_at", sa.DateTime, nullable=True),
        sa.UniqueConstraint("month", "user_id", name="uq_payroll_payment"),
    )
    op.create_index("ix_payroll_payments_month", "payroll_payments", ["month"])
    op.create_index("ix_payroll_payments_user_id", "payroll_payments", ["user_id"])
    op.create_index("ix_payroll_payments_id", "payroll_payments", ["id"])


def downgrade() -> None:
    op.drop_table("payroll_payments")
