"""supplier_payments.branch_id: which branch's drawer a cash supplier payment came out of.

Revision ID: 0007_supplier_payment_branch
Revises: 0006_register_missing_fks
Create Date: 2026-11-27

Before this, a cash supplier payment lowered the expected cash of every branch's open shift and showed in
every branch's daily closing. Old rows are filled from the branch of the user who paid (paid_by).

Safety: if a row cannot be mapped (no paid_by, or the user has no branch) the upgrade stops before changing
anything and lists the rows. Take a backup first. Rollback: `alembic downgrade 0006_register_missing_fks`
drops the column (the branch information is lost, the amounts and dates stay).
"""
from alembic import op
import sqlalchemy as sa

revision = "0007_supplier_payment_branch"
down_revision = "0006_register_missing_fks"
branch_labels = None
depends_on = None


def _has_column(bind) -> bool:
    return any(c["name"] == "branch_id" for c in sa.inspect(bind).get_columns("supplier_payments"))


def upgrade() -> None:
    bind = op.get_bind()
    have = _has_column(bind)
    # rows that still need a branch (the app's startup ALTER may already have added the empty column)
    where = "branch_id IS NULL" if have else "1 = 1"
    unmapped = bind.execute(sa.text(
        "SELECT p.id, p.paid_by FROM supplier_payments p LEFT JOIN users u ON u.id = p.paid_by "
        f"WHERE {where.replace('branch_id', 'p.branch_id')} AND u.branch_id IS NULL ORDER BY p.id")).all()
    if unmapped:
        rows = ", ".join(f"payment {r.id} (paid_by {r.paid_by})" for r in unmapped[:50])
        raise RuntimeError(
            "Migration 0007 stopped and changed nothing. These supplier payments have no payer branch to copy: "
            f"{rows}. Set users.branch_id for the payer, or set supplier_payments.branch_id by hand, then run the upgrade again.")
    if not have:
        with op.batch_alter_table("supplier_payments") as b:  # batch: SQLite cannot add a foreign key by ALTER
            b.add_column(sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id", name="fk_supplier_payments_branch"), nullable=True))
            b.create_index("ix_supplier_payments_branch_id", ["branch_id"])
    op.execute(sa.text(
        "UPDATE supplier_payments SET branch_id = (SELECT u.branch_id FROM users u WHERE u.id = supplier_payments.paid_by) "
        "WHERE branch_id IS NULL"))


def downgrade() -> None:
    bind = op.get_bind()
    if _has_column(bind):
        # The app's start-up ALTER can add the column without the index, so only drop the index when it is there
        # (a failed DROP INDEX would also abort the whole PostgreSQL transaction).
        has_index = any(i["name"] == "ix_supplier_payments_branch_id" for i in sa.inspect(bind).get_indexes("supplier_payments"))
        with op.batch_alter_table("supplier_payments") as b:
            if has_index:
                b.drop_index("ix_supplier_payments_branch_id")
            b.drop_column("branch_id")
