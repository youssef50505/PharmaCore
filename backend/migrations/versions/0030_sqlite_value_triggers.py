"""SQLite trigger guards for the same value rules 0023 added as CHECK constraints on PostgreSQL.

Revision ID: 0030_sqlite_value_triggers
Revises: 0029_controlled_register
Create Date: 2026-11-30

SQLite cannot add a CHECK constraint without rebuilding the table, so existing desktop files get BEFORE INSERT/UPDATE
triggers that enforce the same rules from app.core.db_constraints.VALUE_CHECKS. Fresh SQLite installs keep the model
CHECKs; the triggers are harmless extra guards there.

Safety: nothing is deleted or changed. Before adding anything, the revision counts the rows that break each rule.
If there are any, it stops, changes nothing and lists them, so the owner can fix them (Settings > Data integrity) and
run the upgrade again. Take a backup first. Rollback: `alembic downgrade 0029_controlled_register`.
"""
import re

from alembic import op
import sqlalchemy as sa

from app.core import db_constraints as dc

revision = "0030_sqlite_value_triggers"
down_revision = "0029_controlled_register"
branch_labels = None
depends_on = None


def _new(cond: str) -> str:
    col = cond.split()[0]
    return re.sub(rf"\b{re.escape(col)}\b", f"NEW.{col}", cond)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    problems = []
    for table, checks in dc.VALUE_CHECKS.items():
        for name, cond in checks:
            n = bind.execute(sa.text(f"SELECT count(*) FROM {table} WHERE NOT COALESCE(({cond}), 1)")).scalar()
            if n:
                ids = [r[0] for r in bind.execute(sa.text(f"SELECT id FROM {table} WHERE NOT COALESCE(({cond}), 1) ORDER BY id LIMIT 10")).all()]
                problems.append(f"{table}: {n} row(s) break '{cond}' (ids {ids})")
    if problems:
        raise RuntimeError(
            "Migration 0030 stopped and changed nothing. Existing data breaks a rule the new database guard enforces:\n  - "
            + "\n  - ".join(problems) + "\nFix these rows (the integrity scan lists them), then run the upgrade again.")
    for table, checks in dc.VALUE_CHECKS.items():
        for name, cond in checks:
            new_cond = _new(cond)
            op.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_ins BEFORE INSERT ON {table} "
                       f"WHEN NOT COALESCE(({new_cond}), 1) BEGIN SELECT RAISE(ABORT, '{name} violated: {cond}'); END")
            op.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_upd BEFORE UPDATE ON {table} "
                       f"WHEN NOT COALESCE(({new_cond}), 1) BEGIN SELECT RAISE(ABORT, '{name} violated: {cond}'); END")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    for checks in dc.VALUE_CHECKS.values():
        for name, _cond in checks:
            op.execute(f"DROP TRIGGER IF EXISTS {name}_ins")
            op.execute(f"DROP TRIGGER IF EXISTS {name}_upd")
