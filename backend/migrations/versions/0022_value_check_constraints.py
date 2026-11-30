"""CHECK constraints for money and counts that must never be negative (PostgreSQL).

Revision ID: 0022_value_check_constraints
Revises: 0021_movement_customer_indexes
Create Date: 2026-11-30

Adds the guards listed in app.core.db_constraints.VALUE_CHECKS: salary, customer debt, bonus, drawer opening cash and
loose units must be >= 0, expense and advance amounts must be > 0. These are the same rules the read-only integrity
scan reports as errors.

Safety: nothing is deleted or changed. Before adding anything, the revision counts the rows that break each rule.
If there are any, it stops, changes nothing and lists them, so the owner can fix them (Settings > Data integrity) and
run the upgrade again. Take a backup first. Rollback: `alembic downgrade 0021_movement_customer_indexes`.
SQLite files are left as they are (a CHECK there needs a table rebuild); fresh SQLite installs get the checks from the models.
"""
from alembic import op
import sqlalchemy as sa

from app.core import db_constraints as dc

revision = "0022_value_check_constraints"
down_revision = "0021_movement_customer_indexes"
branch_labels = None
depends_on = None


def _existing(bind) -> set[str]:
    return {r[0] for r in bind.exec_driver_sql("SELECT conname FROM pg_constraint").all()}


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    have = _existing(bind)
    problems = []
    for table, checks in dc.VALUE_CHECKS.items():
        for name, cond in checks:
            if name in have:
                continue
            n = bind.execute(sa.text(f"SELECT count(*) FROM {table} WHERE NOT COALESCE(({cond}), TRUE)")).scalar()
            if n:
                ids = [r[0] for r in bind.execute(sa.text(f"SELECT id FROM {table} WHERE NOT COALESCE(({cond}), TRUE) ORDER BY id LIMIT 10")).all()]
                problems.append(f"{table}: {n} row(s) break '{cond}' (ids {ids})")
    if problems:
        raise RuntimeError(
            "Migration 0022 stopped and changed nothing. Existing data breaks a rule the new database guard enforces:\n  - "
            + "\n  - ".join(problems) + "\nFix these rows (the integrity scan lists them), then run the upgrade again.")
    for table, checks in dc.VALUE_CHECKS.items():
        for name, cond in checks:
            if name not in have:
                op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({cond})")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table, checks in dc.VALUE_CHECKS.items():
        for name, _cond in checks:
            op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
