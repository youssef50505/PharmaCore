"""Money columns: FLOAT to NUMERIC (exact), reversible.

Revision ID: 0011_money_numeric
Revises: 0010_revoked_tokens
Create Date: 2026-11-27

Totals become NUMERIC(14,2), per-unit prices and costs NUMERIC(14,4). Existing values are rounded to the
column scale first (the application already rounds money to 2 decimals before writing), so the only values
that change are float noise such as 12.299999999999999 -> 12.30.

Before this runs on real data: take a backup (docs/migrations.md), run it on a copy, compare totals with
`python scripts/money_totals.py` before and after. Rollback: `alembic downgrade 0010_revoked_tokens`
(converts back to FLOAT, values stay as they are) or restore the backup.
"""
from app.core.migration_helpers import convert_money_columns

revision = "0011_money_numeric"
down_revision = "0010_revoked_tokens"
branch_labels = None
depends_on = None

# (table, column, decimal places)
COLUMNS = [
    ("users", "salary", 2),
    ("salary_history", "old_salary", 2),
    ("salary_history", "new_salary", 2),
    ("suppliers", "balance_due", 2),
    ("purchase_orders", "total_amount", 2),
    ("purchase_orders", "paid_amount", 2),
    ("supplier_payments", "amount", 2),
    ("supplier_credit_notes", "amount", 2),
    ("supplier_credit_notes", "applied_amount", 2),
    ("expenses", "amount", 2),
    ("payroll_bonuses", "amount", 2),
    ("shifts", "opening_cash", 2),
    ("shifts", "expected_cash", 2),
    ("shifts", "counted_cash", 2),
    ("shifts", "difference", 2),
    ("shift_handovers", "counted_cash", 2),
    ("shift_handovers", "expected_cash", 2),
    ("shift_handovers", "difference", 2),
    ("employee_advances", "amount", 2),
    ("advance_installments", "amount", 2),
    ("cash_out_requests", "amount", 2),
]


def upgrade() -> None:
    convert_money_columns(COLUMNS, to_numeric=True)


def downgrade() -> None:
    convert_money_columns(COLUMNS, to_numeric=False)
