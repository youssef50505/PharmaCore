"""Composite and lookup performance indexes for high-load queries.

Revision ID: 0013_high_load_indexes
Revises: 0012_money_numeric_rest
Create Date: 2026-11-27

Adds idempotent indexes on purchase_order_items, medicine_batches, sales, and medicines.
"""
from alembic import op

revision = "0013_high_load_indexes"
down_revision = "0012_money_numeric_rest"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_po_items_po_id", "purchase_order_items", "purchase_order_id"),
    ("ix_batches_branch_status_expiry", "medicine_batches", "branch_id, status, expiry_date"),
    ("ix_sales_branch_status_created", "sales", "branch_id, status, created_at"),
    ("ix_medicines_ingredient_strength", "medicines", "active_ingredient, strength"),
)


def upgrade() -> None:
    for name, table, cols in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})")


def downgrade() -> None:
    for name, _table, _cols in reversed(INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {name}")
