"""pg_trgm GIN indexes that make the ILIKE '%term%' searches fast on PostgreSQL.

Needs a database whose collation is UTF-8 aware (for example C.UTF-8 or en_US.UTF-8). In the plain "C" locale
pg_trgm ignores non-ASCII letters, so Arabic searches would not use the index (still correct, just slow).
SQLite is never touched.

pg_trgm is optional. When the server does not ship it (a PostgreSQL installed without postgresql-contrib) or the
role may not create extensions (the usual arrangement on a managed provider), the same columns get a plain btree
index instead: search stays correct and the install completes, it is only slower on a large table.
"""
import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.shared.search import _AR_MAP

logger = logging.getLogger(__name__)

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
    return [f"DROP INDEX IF EXISTS {fold_index_name(t, c)}" for t, cols in FOLD_COLUMNS.items() for c in cols] + \
        drop_fold_fallback_statements()


def index_name(table: str, column: str) -> str:
    return f"ix_{table}_{column}_trgm"


def create_statements():
    return [
        f"CREATE INDEX IF NOT EXISTS {index_name(t, c)} ON {t} USING gin ({c} gin_trgm_ops)"
        for t, cols in TRGM_COLUMNS.items()
        for c in cols
    ]


def drop_statements():
    return [f"DROP INDEX IF EXISTS {index_name(t, c)}" for t, cols in TRGM_COLUMNS.items() for c in cols] + \
        drop_fallback_statements()


def fallback_index_name(table: str, column: str) -> str:
    return f"ix_{table}_{column}_search"


def create_fallback_statements():
    """Plain btree indexes for the servers where pg_trgm cannot be created: search is correct, only slower."""
    return [
        f"CREATE INDEX IF NOT EXISTS {fallback_index_name(t, c)} ON {t} ({c})"
        for t, cols in TRGM_COLUMNS.items()
        for c in cols
    ]


def drop_fallback_statements():
    return [f"DROP INDEX IF EXISTS {fallback_index_name(t, c)}" for t, cols in TRGM_COLUMNS.items() for c in cols]


def fold_fallback_index_name(table: str, column: str) -> str:
    return f"ix_{table}_{column}_fold_search"


def create_fold_fallback_statements():
    return [
        f"CREATE INDEX IF NOT EXISTS {fold_fallback_index_name(t, c)} ON {t} (({_fold_sql(c)}))"
        for t, cols in FOLD_COLUMNS.items()
        for c in cols
    ]


def drop_fold_fallback_statements():
    return [f"DROP INDEX IF EXISTS {fold_fallback_index_name(t, c)}" for t, cols in FOLD_COLUMNS.items() for c in cols]


def ensure_extension(connection) -> bool:
    """True when this server can serve the trigram indexes, False when the plain ones stand in for them.

    Nothing here raises. A pharmacy whose PostgreSQL was installed without contrib, or whose provider keeps
    extension creation in its own console, must still finish `alembic upgrade head` and open: search degrades to
    plain btree indexes instead of the install dying. CREATE EXTENSION runs inside a savepoint, so a refusal
    cannot poison the migration's transaction.
    """
    available = connection.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'pg_trgm'")).scalar()
    if not available:
        logger.warning(
            "pg_trgm is not available on this PostgreSQL server (install postgresql-contrib, or the provider's "
            "equivalent, for faster search); the search indexes fall back to plain btree indexes."
        )
        return False
    try:
        with connection.begin_nested():
            connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    except SQLAlchemyError as exc:
        logger.warning(
            "pg_trgm is installed but this role may not create it (%s); the search indexes fall back to plain "
            "btree indexes. Create the extension once as a superuser for the trigram ones.",
            exc,
        )
        return False
    return True


def create_all(connection) -> None:
    if not ensure_extension(connection):
        for stmt in create_fallback_statements():
            connection.exec_driver_sql(stmt)
        return
    for stmt in drop_fallback_statements():
        connection.exec_driver_sql(stmt)
    for stmt in create_statements():
        connection.exec_driver_sql(stmt)


def create_fold_all(connection) -> None:
    if not ensure_extension(connection):
        for stmt in create_fold_fallback_statements():
            connection.exec_driver_sql(stmt)
        return
    for stmt in drop_fold_fallback_statements():
        connection.exec_driver_sql(stmt)
    for stmt in create_fold_statements():
        connection.exec_driver_sql(stmt)
