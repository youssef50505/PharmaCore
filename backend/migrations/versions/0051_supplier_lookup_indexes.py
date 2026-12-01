"""Index the per-supplier lookups on the Suppliers page.

Revision ID: 0051_supplier_lookup_indexes
Revises: 0050_open_recall_unique_lot
Create Date: 2026-12-01

purchase_orders, supplier_payments, supplier_credit_notes and medicine_batches were all read by supplier_id
(supplier list totals, statement, payments, credit notes, returnable batches, payables aging) with no index on
that column, so each supplier screen scanned the whole table. Additive and idempotent (IF NOT EXISTS). Nothing is
deleted or recomputed. Rollback drops the indexes.
"""
from alembic import op

revision = "0051_supplier_lookup_indexes"
down_revision = "0050_open_recall_unique_lot"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_purchase_orders_supplier_status", "purchase_orders", "supplier_id, status"),
    ("ix_supplier_payments_supplier_paid", "supplier_payments", "supplier_id, paid_at"),
    ("ix_supplier_credit_notes_supplier", "supplier_credit_notes", "supplier_id"),
    ("ix_batches_supplier", "medicine_batches", "supplier_id"),
)


def upgrade() -> None:
    for name, table, cols in INDEXES:
        op.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table} ({cols})")


def downgrade() -> None:
    for name, _table, _cols in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
