"""Register the foreign keys that were missing on eleven columns.

`docs/database-erd.md` lists fifteen `*_id` / `*_by` shaped columns that look like foreign keys but
were never declared, so the database cannot stop an orphan row in them. This revision types the
eleven that really are foreign keys and leaves five alone on purpose (see SKIPPED below).

Nothing is deleted. The upgrade first counts orphans per column and raises with the table, the
column and the count if any exist, so a database that already holds orphans stops the migration with
a readable message instead of failing halfway through a table rebuild.

ON DELETE RESTRICT is deliberate: an audit row, a sale or a stock movement must not be able to lose
the session or driver it points at. If a parent row ever has to be removed, the right fix is to clear
or reassign the reference first, not to silently orphan history.

Revision ID: 0006_register_missing_fks
Revises: 0005_bonus_unique_idempotency
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_register_missing_fks"
down_revision = "0005_bonus_unique_idempotency"
branch_labels = None
depends_on = None

# (child table, child column, parent table, parent column)
FKS = [
    ("audit_logs", "session_id", "work_sessions", "id"),
    ("audit_logs", "branch_id", "branches", "id"),
    ("expenses", "session_id", "work_sessions", "id"),
    ("sales", "session_id", "work_sessions", "id"),
    ("sales", "driver_id", "drivers", "id"),
    ("shifts", "opened_session_id", "work_sessions", "id"),
    ("shifts", "closed_session_id", "work_sessions", "id"),
    ("cash_out_requests", "session_id", "work_sessions", "id"),
    ("supplier_payments", "session_id", "work_sessions", "id"),
    ("stock_movements", "session_id", "work_sessions", "id"),
]

# Left untyped on purpose. Each one is documented in docs/database-erd.md.
SKIPPED = {
    "suppliers.tax_id": "a tax registration number, not a row id",
    "audit_logs.entity_id": "polymorphic: the id of a row in whichever table entity_type names",
    "work_sessions.device_id": "a browser device string, not a row id",
    "stock_movements.reference_id": "polymorphic: purchase order, sale, transfer or adjustment id",
    "cash_out_requests.expense_id": "a live code path deletes the expense (app/routers/shifts.py), "
    "so RESTRICT would turn that delete into an error; the column needs a product decision first",
}


# SQLite reflects constraints without names, so batch mode needs the same convention to name them.
NAMING = {"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"}


def _constraint_name(table: str, column: str, parent: str) -> str:
    return f"fk_{table}_{column}_{parent}"


def _existing_foreign_keys(bind, table: str) -> list:
    """[(constrained column, referred table)] already on the table."""
    found = []
    for fk in sa.inspect(bind).get_foreign_keys(table):
        for column in fk.get("constrained_columns") or []:
            found.append((column, fk.get("referred_table")))
    return found


def _real_constraint_name(bind, table: str, column: str, parent: str) -> str:
    """The name the database actually holds. The baseline builds the schema from the models, so a
    constraint can exist under SQLAlchemy's generated name instead of ours."""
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
    return _constraint_name(table, column, parent)


def _has_foreign_key(bind, table: str, column: str, parent: str) -> bool:
    return (column, parent) in _existing_foreign_keys(bind, table)


def _orphan_counts(bind) -> list:
    found = []
    for table, column, parent, parent_column in FKS:
        count = bind.execute(
            sa.text(
                f"SELECT COUNT(*) FROM {table} "
                f"WHERE {column} IS NOT NULL AND {column} NOT IN (SELECT {parent_column} FROM {parent})"
            )
        ).scalar()
        if count:
            found.append((table, column, parent, parent_column, int(count)))
    return found


def upgrade() -> None:
    bind = op.get_bind()
    orphans = _orphan_counts(bind)
    if orphans:
        detail = "\n".join(
            f"  {table}.{column}: {count} row(s) point at no row in {parent}.{parent_column}"
            for table, column, parent, parent_column, count in orphans
        )
        raise RuntimeError(
            "Refusing to add foreign keys: orphan rows found. Nothing was deleted.\n"
            f"{detail}\n"
            "Fix or clear these references, then run the migration again."
        )
    for table, column, parent, parent_column in FKS:
        if _has_foreign_key(bind, table, column, parent):
            # A database created from the models (the baseline builds the schema with create_all)
            # already has the constraint. Only databases from before the model change need it added.
            continue
        with op.batch_alter_table(table) as batch:
            batch.create_foreign_key(
                _constraint_name(table, column, parent),
                parent,
                [column],
                [parent_column],
                ondelete="RESTRICT",
            )


def downgrade() -> None:
    bind = op.get_bind()
    for table, column, parent, parent_column in reversed(FKS):
        if not _has_foreign_key(bind, table, column, parent):
            continue
        with op.batch_alter_table(table, naming_convention=NAMING) as batch:
            batch.drop_constraint(_real_constraint_name(bind, table, column, parent), type_="foreignkey")
