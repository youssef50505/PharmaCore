"""Start-up schema check. It never changes the schema: that is Alembic's job (`python -m app.safe_upgrade`).

The application refuses to start on a database that is behind the code, with a message that says what is
missing and how to fix it, instead of failing later on the first query that touches a missing column.
"""
import sys

from sqlalchemy import inspect

from app.core.database import Base


class SchemaOutOfDate(RuntimeError):
    """The database is behind the application code and must be upgraded before the app can serve it."""


def missing_columns(engine) -> list[str]:
    """`table.column` for every model column that an existing table lacks. Tables that do not exist yet are
    not listed: create_all builds them."""
    insp = inspect(engine)
    existing = set(insp.get_table_names())
    missing = []
    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue
        have = {c["name"] for c in insp.get_columns(table.name)}
        missing.extend(f"{table.name}.{c.name}" for c in table.columns if c.name not in have)
    return missing


def _revisions(engine):
    """(revision stored in the database or None when never tracked, newest revision in backend/migrations)."""
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import text

    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    cfg = Config()
    cfg.set_main_option("script_location", str(root / "migrations"))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
    except Exception:
        row = None
    return (row[0] if row else None), head


def schema_is_behind(engine) -> bool:
    """True when columns are missing or the stored Alembic revision differs from head (same test as the start-up guard)."""
    if missing_columns(engine):
        return True
    current, head = _revisions(engine)
    return current is not None and current != head


def assert_schema_current() -> None:
    """Check the application's own database. Raise SchemaOutOfDate when columns are missing or the Alembic revision differs from head."""
    from app.core.database import engine
    problems = []
    missing = missing_columns(engine)
    if missing:
        shown = ", ".join(missing[:10]) + (f" and {len(missing) - 10} more" if len(missing) > 10 else "")
        problems.append(f"missing columns: {shown}")
    current, head = _revisions(engine)
    if current is not None and current != head:
        problems.append(f"database revision {current} differs from the newest one, {head}")
    if problems:
        raise SchemaOutOfDate(
            "The database schema is older than this version of PharmaCore (" + "; ".join(problems) + "). "
            "Nothing was changed. Take a backup and run `python -m app.safe_upgrade` (desktop: the pre-start upgrade), "
            "then start again. See docs/migrations.md."
        )
