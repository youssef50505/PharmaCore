"""pg_trgm GIN indexes for medicine and customer search (PostgreSQL only).

Revision ID: 0006_pg_trgm_search_indexes
Revises: 0005_bonus_unique_idempotency

Upgrade creates the pg_trgm extension and 9 indexes (medicines: name_en, name_ar, brand_name, active_ingredient,
barcode; customers: name_en, name_ar, phone, address). No stored data is changed. It fails with a clear error, and
changes nothing, if the server has no pg_trgm. Safe to run twice. SQLite: does nothing.
Rollback: `alembic downgrade 0005_bonus_unique_idempotency` drops the 9 indexes (the extension is kept).
Note: build time grows with table size; take a backup first (docs/migrations.md).
"""
from alembic import op

from app import search_indexes

revision = "0006_pg_trgm_search_indexes"
down_revision = "0005_bonus_unique_idempotency"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    search_indexes.create_all(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for stmt in search_indexes.drop_statements():
        bind.exec_driver_sql(stmt)
