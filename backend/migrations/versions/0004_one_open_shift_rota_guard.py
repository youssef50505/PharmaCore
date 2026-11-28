"""One open shift per branch, and no overlapping rota slots (PostgreSQL).

Revision ID: 0004_one_open_shift_rota_guard
Revises: 0003_payroll_month_locks
Create Date: 2026-11-27

Adds database-level guards behind the application checks:
  * unique partial index on shifts(branch_id) WHERE status = 'open' (PostgreSQL and SQLite)
  * exclusion constraint on rota_entries so one employee's slots cannot overlap, week wrap included
    (PostgreSQL 14+ only; SQLite and older PostgreSQL keep the application check)

Safety: nothing is deleted or changed. If existing rows already break a rule the upgrade stops before
touching anything and lists the rows, so the owner can fix them by hand and run it again.
Take a backup first. Rollback: `alembic downgrade 0003_payroll_month_locks` drops the index and the constraint.
"""
from alembic import op
import sqlalchemy as sa

from app.core import db_constraints as dc

revision = "0004_one_open_shift_rota_guard"
down_revision = "0003_payroll_month_locks"
branch_labels = None
depends_on = None


def _index_exists(bind) -> bool:
    return any(i["name"] == dc.SHIFT_INDEX for i in sa.inspect(bind).get_indexes("shifts"))


def _constraint_exists(bind) -> bool:
    return bool(bind.exec_driver_sql("SELECT 1 FROM pg_constraint WHERE conname = %s", (dc.ROTA_CONSTRAINT,)).first())


def upgrade() -> None:
    bind = op.get_bind()
    problems = []
    if not _index_exists(bind):
        dup = bind.execute(sa.text(
            "SELECT branch_id, count(*) AS n, min(id) AS first_id, max(id) AS last_id FROM shifts "
            "WHERE status = 'open' GROUP BY branch_id HAVING count(*) > 1 ORDER BY branch_id")).all()
        for r in dup:
            problems.append(f"branch {r.branch_id} has {r.n} open shifts (ids from {r.first_id} to {r.last_id}); close all but one")
    rota = dc.pg_supports_rota_constraint(bind)
    if rota and not _constraint_exists(bind):
        for r in bind.exec_driver_sql(dc.rota_overlap_pairs_sql()).all():
            problems.append(f"rota slots {r.a_id} and {r.b_id} of user {r.user_id} overlap; fix or delete one of them")
    if problems:
        raise RuntimeError(
            "Migration 0004 stopped and changed nothing. Existing data breaks a rule the new database guard enforces:\n  - "
            + "\n  - ".join(problems[:50]) + "\nFix these rows, then run the upgrade again.")
    if not _index_exists(bind):
        op.create_index(dc.SHIFT_INDEX, "shifts", ["branch_id"], unique=True,
                        postgresql_where=sa.text("status = 'open'"), sqlite_where=sa.text("status = 'open'"))
    if rota and not _constraint_exists(bind):
        op.execute(dc.ROTA_ADD_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(dc.ROTA_DROP_SQL)
    if _index_exists(bind):
        op.drop_index(dc.SHIFT_INDEX, table_name="shifts")
