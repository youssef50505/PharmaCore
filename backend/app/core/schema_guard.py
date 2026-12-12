"""Start-up schema check. It never changes the schema: that is Alembic's job (`python -m app.safe_upgrade`).

The application refuses to start on a database that is behind the code, with a message that says what is
missing and how to fix it, instead of failing later on the first query that touches a missing column.
"""
import sys

from sqlalchemy import inspect

from app.core.database import Base


class SchemaOutOfDate(RuntimeError):
    """The database is behind the application code and must be upgraded before the app can serve it."""


def missing_relations(engine) -> list[str]:
    """Every foreign key the models declare that the database does not have, plus every named unique index.

    The columns and the Alembic revision say nothing about this. A restore interrupted between loading the data and
    building the constraints (a power cut, a killed process) leaves all 81 tables, every row and the right revision,
    with 0 of 171 foreign keys and 16 unique indexes gone - measured on a 200k-invoice database, which then accepted
    a duplicate invoice number. A guard that passes that database is worse than no guard: the shop keeps selling and
    nothing on file can put the books back together.

    Compared the two ways that cannot cry wolf on a healthy database: foreign keys by their columns and the table they
    point at (names differ between a create_all and a migrated database), and unique indexes by their declared name -
    a partial or expression index cannot be reflected into columns at all, and a false refusal here would stop a
    working pharmacy, which is worse than the risk it covers."""
    # The models must be registered before the metadata is read: a caller that has not imported them yet would get
    # an empty Base.metadata and a check that passes everything - the exact failure this guard exists to prevent.
    from app import models  # noqa: F401
    from sqlalchemy import text

    insp = inspect(engine)
    existing = set(insp.get_table_names())
    with engine.connect() as conn:
        db_indexes = {row[0] for row in conn.execute(
            text("SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"))} \
            if engine.dialect.name == "postgresql" else set()
    missing: list[str] = []
    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue
        have_fks = {(tuple(fk["constrained_columns"]), fk["referred_table"])
                    for fk in insp.get_foreign_keys(table.name)}
        for constraint in table.constraints:
            if constraint.__class__.__name__ == "ForeignKeyConstraint":
                cols = tuple(column.name for column in constraint.columns)
                if (cols, constraint.referred_table.name) not in have_fks:
                    missing.append(f"{table.name}({', '.join(cols)}) -> {constraint.referred_table.name}")
        if db_indexes:
            for index in table.indexes:
                if index.unique and index.name and index.name not in db_indexes:
                    missing.append(f"unique index {index.name} on {table.name}")
    return missing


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
    """(revision stored in the database or None when never tracked, newest revision in backend/migrations,
    every revision this build ships)."""
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import text

    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    cfg = Config()
    cfg.set_main_option("script_location", str(root / "migrations"))
    script = ScriptDirectory.from_config(cfg)
    head = script.get_current_head()
    known = {rev.revision for rev in script.walk_revisions()}
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT version_num FROM alembic_version")).first()
    except Exception:
        row = None
    return (row[0] if row else None), head, known


def schema_is_behind(engine) -> bool:
    """True when columns are missing or the stored Alembic revision differs from head (same test as the start-up guard)."""
    if missing_columns(engine):
        return True
    current, head, _known = _revisions(engine)
    return current is not None and current != head


def assert_schema_current() -> None:
    """Check the application's own database. Raise SchemaOutOfDate when columns are missing or the Alembic revision differs from head."""
    from app.core.database import engine
    problems = []
    missing_rels = missing_relations(engine)
    if missing_rels:
        shown = ", ".join(missing_rels[:6]) + (f" and {len(missing_rels) - 6} more" if len(missing_rels) > 6 else "")
        raise SchemaOutOfDate(
            f"The database is missing {len(missing_rels)} foreign keys or unique indexes this version of PharmaCore "
            f"needs ({shown}). This is what an interrupted restore leaves behind: the tables and the rows are there, "
            "the constraints are not, and the shop would keep selling duplicate invoice numbers. Nothing was changed. "
            "Restore the snapshot taken before that restore (Security -> Backups), then start again. "
            f"الداتابيز ناقصة {len(missing_rels)} مفتاح أجنبي أو فهرس فريد. ده اللي بيسيبه استرجاع اتقطع في النص: "
            "الجداول والصفوف موجودة والقيود مش موجودة، والصيدلية هتفضل تبيع بأرقام فواتير مكررة. "
            "مفيش حاجة اتغيرت. رجّع النسخة اللي اتاخدت قبل الاسترجاع (الأمان ← النسخ الاحتياطي) وبعدها شغّل التطبيق."
        )
    missing = missing_columns(engine)
    if missing:
        shown = ", ".join(missing[:10]) + (f" and {len(missing) - 10} more" if len(missing) > 10 else "")
        problems.append(f"missing columns: {shown}")
    current, head, known = _revisions(engine)
    if current is not None and current != head:
        if current not in known:
            # The database was migrated by a build that ships migrations this one does not have. It is newer, not
            # older, and safe_upgrade refuses it, so the old message sent the operator to the one command that
            # cannot help. "Can't locate revision" is the wording the desktop shell matches for its newer screen.
            raise SchemaOutOfDate(
                f"Can't locate revision {current}: this database is newer than this version of PharmaCore "
                f"(the newest revision this version knows is {head}). It was migrated by a newer version of the "
                "app, or its revision was set by hand. Nothing was changed. Install the newer version again, or "
                "restore the backup taken before that update. Do not run `python -m app.safe_upgrade`: it refuses "
                "a newer database and changes nothing. See docs/migrations.md."
            )
        problems.append(f"database revision {current} differs from the newest one, {head}")
    if problems:
        raise SchemaOutOfDate(
            "The database schema is older than this version of PharmaCore (" + "; ".join(problems) + "). "
            "Nothing was changed. Take a backup and run `python -m app.safe_upgrade` (desktop: the pre-start upgrade), "
            "then start again. See docs/migrations.md."
        )
