"""Money columns, second batch: medicines, stock, purchases, customers, sales and returns. FLOAT to NUMERIC, reversible.

Revision ID: 0012_money_numeric_rest
Revises: 0011_money_numeric
Create Date: 2026-11-27

Totals become NUMERIC(14,2), per-unit prices and costs NUMERIC(14,4). Existing values are rounded to the
column scale first, so the only values that change are float noise such as 12.299999999999999 -> 12.30.
Same method as 0011_money_numeric. A value too large for the column stops the run before anything changes.

Before this runs on real data: take a backup (docs/migrations.md), run it on a copy, compare totals with
`python scripts/money_totals.py` before and after. Rollback: `alembic downgrade 0011_money_numeric`
(converts back to FLOAT, values stay as they are) or restore the backup.
"""
from app.core.migration_helpers import convert_money_columns

revision = "0012_money_numeric_rest"
down_revision = "0011_money_numeric"
branch_labels = None
depends_on = None

# (table, column, decimal places)
COLUMNS = [
    ("medicines", "purchase_price", 4),
    ("medicines", "selling_price", 4),
    ("medicine_batches", "purchase_price", 4),
    ("medicine_batches", "selling_price", 4),
    ("stock_movements", "unit_cost", 4),
    ("purchase_order_items", "unit_cost", 4),
    ("customers", "debt_balance", 2),
    ("sales", "wallet_fee", 2),
    ("sales", "subtotal", 2),
    ("sales", "discount_amount", 2),
    ("sales", "tax_amount", 2),
    ("sales", "total_amount", 2),
    ("sales", "total_cost", 2),
    ("sales", "amount_paid", 2),
    ("sales", "change_amount", 2),
    ("sale_items", "unit_price", 4),
    ("sale_items", "unit_cost", 4),
    ("sale_items", "discount_amount", 2),
    ("sale_items", "line_total", 2),
    ("sale_returns", "refund_amount", 2),
    ("sale_return_items", "unit_price", 4),
    ("sale_return_items", "amount", 2),
]


def upgrade() -> None:
    convert_money_columns(COLUMNS, to_numeric=True)


def downgrade() -> None:
    convert_money_columns(COLUMNS, to_numeric=False)
