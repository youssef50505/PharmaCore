"""One supplier per name pair (English and Arabic, trimmed, case-insensitive).

Revision ID: 0053_supplier_name_pair_unique
Revises: 0052_credit_paid_return_split
Create Date: 2026-12-01

Two terminals creating "the same" supplier at the same moment both passed the application check and
inserted twins, splitting the payable ledger across two ids. The service rejects a duplicate
(name_en, name_ar) pair with 409 supplier_name_taken; this index is the backstop that makes a twin
impossible even under a race the application check cannot see. The index compares the names exactly
like the service does: trimmed and case-insensitive on BOTH fields.

Rows that already share a name pair are NOT touched: this revision stops with a message listing them,
so the pharmacy can decide which row is real. Rollback: `alembic downgrade 0052_credit_paid_return_split`
drops the index and changes no data.
"""
from alembic import op
import sqlalchemy as sa

revision = "0053_supplier_name_pair_unique"
down_revision = "0052_credit_paid_return_split"
branch_labels = None
depends_on = None

TABLE = "suppliers"
INDEX = "uq_suppliers_name_pair"


def _duplicates(bind) -> list:
    sql = (
        f"SELECT lower(trim(name_en)) AS en, lower(trim(name_ar)) AS ar, COUNT(*) AS n, "
        f"string_agg(CAST(id AS VARCHAR), ',') AS ids FROM {TABLE} "
        "GROUP BY en, ar HAVING COUNT(*) > 1 ORDER BY n DESC"
    ) if bind.dialect.name == "postgresql" else (
        f"SELECT lower(trim(name_en)) AS en, lower(trim(name_ar)) AS ar, COUNT(*) AS n, "
        f"group_concat(id) AS ids FROM {TABLE} "
        "GROUP BY en, ar HAVING COUNT(*) > 1 ORDER BY n DESC"
    )
    return list(bind.execute(sa.text(sql)))


def upgrade() -> None:
    bind = op.get_bind()
    dupes = _duplicates(bind)
    if dupes:
        listing = "; ".join(f"suppliers {r[3]} named {r[0]!r} / {r[1]!r} x{r[2]}" for r in dupes[:20])
        raise RuntimeError(
            "Cannot add the unique supplier-name index: these rows already share the same English and Arabic "
            f"name (trimmed, case-insensitive): {listing}. Resolve them (rename or merge the wrong row) and run "
            "the migration again. No row was changed or deleted."
        )
    # raw SQL: SQLAlchemy's SQLite reflection skips expression-based indexes, so inspector-driven
    # idempotency would not see this one; IF NOT EXISTS / IF EXISTS work on SQLite and PostgreSQL
    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {INDEX} ON {TABLE} (lower(trim(name_en)), lower(trim(name_ar)))")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
