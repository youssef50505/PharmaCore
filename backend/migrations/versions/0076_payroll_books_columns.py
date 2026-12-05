"""Payroll payments and advances carry what the books need to post the whole pay, not only the net.

Revision ID: 0076_payroll_books_columns
Revises: 0075_transfer_by_unit (the head on main: 0073 movement cost basis, 0074 credit-note unit and 0075 transfer by unit belong to the stock lane and land first; re-pointed to the real head on main right before merging)
Create Date: 2026-12-05

A payroll run books one salaries expense for the net. The insurance and income tax withheld are not booked and the
advance installment is not taken off the advance. These columns hold, for each payment made from now on, the amounts
withheld, so the ledger and the profit and loss can read the whole pay (a later change).

payroll_payments: gross_amount (pay + bonus), insurance_withheld, tax_withheld, advance_booked (the part of the advance
installments that belong to advances whose cash was posted). All NULL on every existing payment: a NULL
insurance_withheld means "booked as the net only", exactly as before, so no recorded month and no closed month moves.
employee_advances: payment_method (cash or bank_transfer, the way the money left) and ledger_booked (true only for an
advance whose own cash movement is posted). Existing advances get ledger_booked = false: they stay manual.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0072_count_line_loose_units` drops the columns and leaves every row as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0076_payroll_books_columns"
down_revision = "0072_count_line_loose_units"
branch_labels = None
depends_on = None

PAYMENT_COLUMNS = ("gross_amount", "insurance_withheld", "tax_withheld", "advance_booked")


def _have(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "payroll_payments" in tables:
        have = _have(bind, "payroll_payments")
        for name in PAYMENT_COLUMNS:
            if name not in have:
                op.add_column("payroll_payments", sa.Column(name, sa.Numeric(14, 2), nullable=True))
    if "employee_advances" in tables:
        have = _have(bind, "employee_advances")
        if "payment_method" not in have:
            op.add_column("employee_advances", sa.Column("payment_method", sa.String(40), nullable=True, server_default="cash"))
        if "ledger_booked" not in have:
            op.add_column("employee_advances", sa.Column("ledger_booked", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "employee_advances" in tables:
        have = _have(bind, "employee_advances")
        for name in ("ledger_booked", "payment_method"):
            if name in have:
                op.drop_column("employee_advances", name)
    if "payroll_payments" in tables:
        have = _have(bind, "payroll_payments")
        for name in PAYMENT_COLUMNS:
            if name in have:
                op.drop_column("payroll_payments", name)
