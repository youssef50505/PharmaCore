"""Helpers shared by Alembic revisions, so each revision file only states what it changes."""
from alembic import op
import sqlalchemy as sa


def real_fk_name(bind, table: str, column: str, fallback: str) -> str:
    """The name the database really holds for the foreign key on table.column.

    The baseline builds the schema from the models, so a constraint can exist under SQLAlchemy's generated
    name instead of the one a revision would give it. SQLite does not name them, so the fallback is used there.
    """
    if bind.dialect.name == "postgresql":
        found = bind.execute(
            sa.text(
                "SELECT con.conname FROM pg_constraint con "
                "JOIN pg_class rel ON rel.oid = con.conrelid "
                "JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey) "
                "WHERE con.contype = 'f' AND rel.relname = :t AND att.attname = :c"
            ),
            {"t": table, "c": column},
        ).scalar()
        if found:
            return found
    return fallback


def _existing_columns(bind, columns):
    """The (table, column, scale) entries that exist in this database."""
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    return [(t, c, s) for t, c, s in columns if t in tables and c in {x["name"] for x in insp.get_columns(t)}]


def _check_fits_numeric(bind, table: str, column: str, scale: int) -> None:
    """Refuse values NUMERIC(14, scale) cannot hold instead of failing half way."""
    too_big = bind.execute(sa.text(f'SELECT count(*) FROM "{table}" WHERE abs("{column}") >= 1e{14 - scale}')).scalar()
    if too_big:
        raise RuntimeError(f"{table}.{column}: {too_big} value(s) too large for NUMERIC(14,{scale}); fix the data first")


def _round_to_scale(bind, table: str, column: str, scale: int) -> None:
    cast = "::numeric" if bind.dialect.name == "postgresql" else ""
    bind.execute(sa.text(f'UPDATE "{table}" SET "{column}" = ROUND("{column}"{cast}, {scale}) WHERE "{column}" IS NOT NULL'))


def _alter_postgres(bind, table: str, items, to_numeric: bool) -> None:
    """One ALTER per table; the USING clause makes the conversion explicit in both directions."""
    parts = [
        f'ALTER COLUMN "{c}" TYPE NUMERIC(14,{s}) USING "{c}"::numeric(14,{s})' if to_numeric
        else f'ALTER COLUMN "{c}" TYPE DOUBLE PRECISION USING "{c}"::double precision'
        for c, s in items
    ]
    bind.execute(sa.text(f'ALTER TABLE "{table}" ' + ", ".join(parts)))


def _alter_sqlite(table: str, items, to_numeric: bool) -> None:
    with op.batch_alter_table(table) as bop:
        for c, s in items:
            numeric = sa.Numeric(14, s, asdecimal=False)
            if to_numeric:
                bop.alter_column(c, type_=numeric, existing_type=sa.Float())
            else:
                bop.alter_column(c, type_=sa.Float(), existing_type=numeric)


def convert_money_columns(columns, to_numeric: bool) -> None:
    """FLOAT <-> NUMERIC for (table, column, scale) entries. Going to NUMERIC rounds to the scale first."""
    bind = op.get_bind()
    by_table: dict = {}
    for table, column, scale in sorted(_existing_columns(bind, columns)):
        by_table.setdefault(table, []).append((column, scale))
    for table, items in by_table.items():
        if to_numeric:
            for column, scale in items:
                _check_fits_numeric(bind, table, column, scale)
                _round_to_scale(bind, table, column, scale)
        if bind.dialect.name == "postgresql":
            _alter_postgres(bind, table, items, to_numeric)
        else:
            _alter_sqlite(table, items, to_numeric)
