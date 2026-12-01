"""One open recall per lot: partial unique index on batch_recalls(medicine_id, lower(batch_number)) where open.

Revision ID: 0050_open_recall_unique_lot
Revises: 0049_sale_items_lot_lookup_index
Create Date: 2026-12-01

create_recall checks is_recalled under a process-local WRITE_LOCK, but the LAN multi-POS server boots several
uvicorn workers against one Postgres, and two workers can pass the check together (main.py:80). This index makes
the database the guard; create_recall translates the IntegrityError into the same recall_already_open 400 the
app check raises.

Additive and idempotent (IF NOT EXISTS). Nothing is deleted or recomputed. If a database somehow holds two open
recalls for one lot, CREATE UNIQUE INDEX fails loudly instead of picking one - resolve the duplicates by closing
one, then re-run the upgrade. Rollback drops the index.
"""
from alembic import op

revision = "0050_open_recall_unique_lot"
down_revision = "0049_sale_items_lot_lookup_index"
branch_labels = None
depends_on = None

NAME = "ux_batch_recalls_open_lot"


def upgrade() -> None:
    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {NAME} ON batch_recalls (medicine_id, lower(batch_number)) WHERE status = 'open'")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {NAME}")
