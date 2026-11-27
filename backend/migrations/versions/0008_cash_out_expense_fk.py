"""Type `cash_out_requests.expense_id` with ON DELETE SET NULL.

The owner's drawer-payment cancel endpoint (`DELETE /api/shifts/{shift_id}/cash-out/{expense_id}`,
`app/routers/shifts.py`) really does delete the expense row: the money never left the drawer, so it
must disappear from the shift totals, and the audit row (`SHIFT_CASH_OUT_VOIDED`) keeps the history.
Soft-deleting instead would mean a new column plus a filter in every financial report, which is a
much larger change than this one and touches finance code.

So the delete stays, and the foreign key is SET NULL: when the expense is gone, the request row loses
its pointer instead of keeping a dangling id. The pre-flight aborts (deleting nothing) if a database
already holds request rows pointing at an expense that no longer exists.

Revision ID: 0008_cash_out_expense_fk
Revises: 0007_supplier_payment_branch
"""
from alembic import op
import sqlalchemy as sa

revision = "0008_cash_out_expense_fk"
down_revision = "0007_supplier_payment_branch"
branch_labels = None
depends_on = None

CONSTRAINT = "fk_cash_out_requests_expense_id_expenses"


def _has_expense_fk(bind) -> bool:
    for fk in sa.inspect(bind).get_foreign_keys("cash_out_requests"):
        if fk.get("referred_table") == "expenses" and "expense_id" in (fk.get("constrained_columns") or []):
            return True
    return False


def _real_constraint_name(bind) -> str:
    """The name the database actually holds: the baseline builds from the models, so the constraint
    can be there under SQLAlchemy's generated name."""
    if bind.dialect.name == "postgresql":
        found = bind.execute(
            sa.text(
                "SELECT con.conname FROM pg_constraint con "
                "JOIN pg_class rel ON rel.oid = con.conrelid "
                "JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey) "
                "WHERE con.contype = 'f' AND rel.relname = 'cash_out_requests' AND att.attname = 'expense_id'"
            )
        ).scalar()
        if found:
            return found
    return CONSTRAINT


def upgrade() -> None:
    bind = op.get_bind()
    orphans = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM cash_out_requests "
            "WHERE expense_id IS NOT NULL AND expense_id NOT IN (SELECT id FROM expenses)"
        )
    ).scalar()
    if orphans:
        raise RuntimeError(
            "Refusing to add the foreign key: orphan rows found. Nothing was deleted.\n"
            f"  cash_out_requests.expense_id: {int(orphans)} row(s) point at no row in expenses.id\n"
            "Clear those references, then run the migration again."
        )
    if _has_expense_fk(bind):
        # The baseline builds the schema from the models, so a database created after the model
        # change already has this constraint. Only older databases need it added here.
        return
    with op.batch_alter_table("cash_out_requests") as batch:
        batch.create_foreign_key(CONSTRAINT, "expenses", ["expense_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    if not _has_expense_fk(op.get_bind()):
        return
    with op.batch_alter_table(
        "cash_out_requests",
        naming_convention={"fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"},
    ) as batch:
        batch.drop_constraint(_real_constraint_name(op.get_bind()), type_="foreignkey")
