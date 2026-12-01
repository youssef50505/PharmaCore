"""Index the recall "who bought from this lot" lookup: sale_items(medicine_id, lower(batch_number)).

Revision ID: 0049_sale_items_lot_lookup_index
Revises: 0048_stock_ledger_covering_index
Create Date: 2026-12-01

The recall detail page finds every sale item of one medicine and lot, compared in lower case. Only
sale_items.medicine_id was indexed, so a fast-selling medicine meant reading all its sale items. lower() on the
column also kept a plain (medicine_id, batch_number) index from being used, so this one is on lower(batch_number).

Additive and idempotent (IF NOT EXISTS). Nothing is deleted or recomputed. Rollback drops the index.
"""
from alembic import op

revision = "0049_sale_items_lot_lookup_index"
down_revision = "0048_stock_ledger_covering_index"
branch_labels = None
depends_on = None

NAME = "ix_sale_items_medicine_lower_batch"


def upgrade() -> None:
    op.execute(f"CREATE INDEX IF NOT EXISTS {NAME} ON sale_items (medicine_id, lower(batch_number))")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {NAME}")
