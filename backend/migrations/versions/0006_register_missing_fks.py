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


def _constraint_name(table: str, column: str, parent: str) -> str:
    return f"fk_{table}_{column}_{parent}"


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
        with op.batch_alter_table(table) as batch:
            batch.create_foreign_key(
                _constraint_name(table, column, parent),
                parent,
                [column],
                [parent_column],
                ondelete="RESTRICT",
            )


def downgrade() -> None:
    for table, column, parent, parent_column in reversed(FKS):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(_constraint_name(table, column, parent), type_="foreignkey")
