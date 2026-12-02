"""pg_trgm GIN indexes that make the ILIKE '%term%' searches fast on PostgreSQL.

Needs a database whose collation is UTF-8 aware (for example C.UTF-8 or en_US.UTF-8). In the plain "C" locale
pg_trgm ignores non-ASCII letters, so Arabic searches would not use the index (still correct, just slow).
SQLite is never touched.
"""
from sqlalchemy import text

from app.shared.search import _AR_MAP

TRGM_COLUMNS = {
    "medicines": ["name_en", "name_ar", "brand_name", "active_ingredient", "barcode"],
    "customers": ["name_en", "name_ar", "phone", "address"],
}

# Columns searched through the Arabic fold chain (shared/search.py fold_arabic_column). Plain trgm
# indexes cannot serve those conditions because the chain is an expression, so each gets a functional
# index on the exact same expression, built here from the same _AR_MAP so the two can never drift.
FOLD_COLUMNS = {
    "medicines": ["name_ar", "brand_name"],
}


def _fold_sql(column: str) -> str:
    expr = f"coalesce({column}, '')"
    for src, dst in _AR_MAP.items():
        expr = f"replace({expr}, '{src}', '{dst}')"
    return expr


def fold_index_name(table: str, column: str) -> str:
    return f"ix_{table}_{column}_fold_trgm"


def create_fold_statements():
    return [
        f"CREATE INDEX IF NOT EXISTS {fold_index_name(t, c)} ON {t} USING gin (({_fold_sql(c)}) gin_trgm_ops)"
        for t, cols in FOLD_COLUMNS.items()
        for c in cols
    ]


def drop_fold_statements():
    return [f"DROP INDEX IF EXISTS {fold_index_name(t, c)}" for t, cols in FOLD_COLUMNS.items() for c in cols]


def index_name(table: str, column: str) -> str:
    return f"ix_{table}_{column}_trgm"


def create_statements():
    return [
        f"CREATE INDEX IF NOT EXISTS {index_name(t, c)} ON {t} USING gin ({c} gin_trgm_ops)"
        for t, cols in TRGM_COLUMNS.items()
        for c in cols
    ]


def drop_statements():
    return [f"DROP INDEX IF EXISTS {index_name(t, c)}" for t, cols in TRGM_COLUMNS.items() for c in cols]


def ensure_extension(connection) -> None:
    """Fail loudly (nothing changed) when the server does not ship pg_trgm; otherwise create it."""
    available = connection.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'")).scalar()
    if not available:
        raise RuntimeError(
            "pg_trgm is not available on this PostgreSQL server, so the search indexes cannot be created. "
            "Install the postgresql-contrib package (or your provider's equivalent), then run the migration again."
        )
    connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")


def create_all(connection) -> None:
    ensure_extension(connection)
    for stmt in create_statements():
        connection.exec_driver_sql(stmt)


def create_fold_all(connection) -> None:
    ensure_extension(connection)
    for stmt in create_fold_statements():
        connection.exec_driver_sql(stmt)
