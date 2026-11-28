"""Indexes for the refund lookup on stock movements and a customer's sales.

Revision ID: 0021_movement_customer_indexes
Revises: 0020_audit_integrity
Create Date: 2026-11-28

stock_movements(reference_type, reference_id, created_at): the finance and profit-loss reports find the first refund
movement of each sale; without it they scan every stock movement (42 ms at 1M rows, 1 ms with the index).
sales(customer_id, created_at): customer list totals and "last purchases" scanned all sales (19 to 22 ms at 200k, 0.1 ms).
Idempotent: safe on a database that already got the indexes from create_all.
"""
from alembic import op

revision = "0021_movement_customer_indexes"
down_revision = "0020_audit_integrity"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_stock_movements_reference", "stock_movements", "reference_type, reference_id, created_at"),
    ("ix_sales_customer_created", "sales", "customer_id, created_at"),
)


def upgrade() -> None:
    for name, table, cols in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})")


def downgrade() -> None:
    for name, _table, _cols in reversed(INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {name}")
