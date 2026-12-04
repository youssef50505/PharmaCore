"""Database guard: a stock batch can never hold negative boxes or negative loose tablets.

Revision ID: 0060_batch_stock_non_negative
Revises: 0059_party_opening_balances
Create Date: 2026-12-04

medicine_batches.quantity had a CHECK only on installs created from the models, and loose_units had no guard at all, so
a bug or a hand edit could write a negative stock line that every stock report then summed. This adds both rules
(app.core.db_constraints.STOCK_CHECKS): a CHECK constraint on PostgreSQL, BEFORE INSERT/UPDATE triggers on SQLite
(a CHECK there needs a table rebuild).

Safety: nothing is deleted or changed. Before adding anything the revision counts the rows that break a rule. If there
are any it stops, changes nothing and lists them (the Data integrity scan lists the same rows), so the owner can fix
them and run the upgrade again. Take a backup first. Idempotent: a guard that already exists is left as it is.
Rollback: `alembic downgrade 0059_party_opening_balances` drops the guards and leaves the data as it is.
"""
import re

from alembic import op
import sqlalchemy as sa

from app.core import db_constraints as dc

revision = "0060_batch_stock_non_negative"
down_revision = "0059_party_opening_balances"
branch_labels = None
depends_on = None


def _rules():
    return [(t, n, c) for t, checks in dc.STOCK_CHECKS.items() for n, c in checks]


def _new(cond: str) -> str:
    col = cond.split()[0]
    return re.sub(rf"\b{re.escape(col)}\b", f"NEW.{col}", cond)


def _refuse_on_bad_rows(bind, only_missing) -> None:
    problems = []
    for table, name, cond in _rules():
        if name in only_missing:
            continue
        n = bind.execute(sa.text(f"SELECT count(*) FROM {table} WHERE NOT COALESCE(({cond}), TRUE)")).scalar()
        if n:
            ids = [r[0] for r in bind.execute(sa.text(f"SELECT id FROM {table} WHERE NOT COALESCE(({cond}), TRUE) ORDER BY id LIMIT 10")).all()]
            problems.append(f"{table}: {n} row(s) break '{cond}' (ids {ids})")
    if problems:
        raise RuntimeError(
            "Migration 0060 stopped and changed nothing. Existing stock rows break a rule the new database guard enforces:\n  - "
            + "\n  - ".join(problems) + "\nFix these batches (Settings > Data integrity lists them), then run the upgrade again.")


def upgrade() -> None:
    bind = op.get_bind()
    if "medicine_batches" not in sa.inspect(bind).get_table_names():
        return
    if bind.dialect.name == "postgresql":
        have = {r[0] for r in bind.exec_driver_sql("SELECT conname FROM pg_constraint").all()}
        _refuse_on_bad_rows(bind, have)
        for table, name, cond in _rules():
            if name not in have:
                op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({cond})")
    elif bind.dialect.name == "sqlite":
        _refuse_on_bad_rows(bind, set())
        for table, name, cond in _rules():
            new_cond = _new(cond)
            op.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_ins BEFORE INSERT ON {table} "
                       f"WHEN NOT COALESCE(({new_cond}), 1) BEGIN SELECT RAISE(ABORT, '{name} violated: {cond}'); END")
            op.execute(f"CREATE TRIGGER IF NOT EXISTS {name}_upd BEFORE UPDATE ON {table} "
                       f"WHEN NOT COALESCE(({new_cond}), 1) BEGIN SELECT RAISE(ABORT, '{name} violated: {cond}'); END")


def downgrade() -> None:
    bind = op.get_bind()
    for table, name, _cond in _rules():
        if bind.dialect.name == "postgresql":
            if name != "ck_batch_quantity_non_negative":  # that one also came from the model on fresh installs: keep it
                op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}")
        elif bind.dialect.name == "sqlite":
            op.execute(f"DROP TRIGGER IF EXISTS {name}_ins")
            op.execute(f"DROP TRIGGER IF EXISTS {name}_upd")
