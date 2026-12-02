"""Functional pg_trgm indexes for Arabic-folded medicine search (PostgreSQL only).

Revision ID: 0057_fold_search_indexes
Revises: 0056_customer_credit_limit
Create Date: 2026-12-02

Medicine search folds name_ar and brand_name through the Arabic fold chain (shared/search.py
fold_arabic_column) before the ILIKE, and the plain trgm indexes from 0009_pg_trgm_search_indexes
cannot serve an expression, so a multi-term search at catalog scale falls back to a sequential scan
(measured: search p95 1284 ms under concurrent load at 50k medicines, over the 1 s budget). Upgrade
adds one functional GIN trgm index per folded column, on the exact same expression, built from the
same _AR_MAP so the index and the query can never drift. No stored data is changed. Safe to run
twice. SQLite: does nothing.
Rollback: `alembic downgrade 0056_customer_credit_limit` drops the two indexes.
Note: build time grows with table size; take a backup first (docs/migrations.md).
"""
from alembic import op

from app.shared import search_indexes

revision = "0057_fold_search_indexes"
down_revision = "0056_customer_credit_limit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    search_indexes.create_fold_all(bind)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for stmt in search_indexes.drop_fold_statements():
        bind.exec_driver_sql(stmt)
