"""Money columns: FLOAT to NUMERIC (exact), reversible.

Revision ID: 0006_money_numeric
Revises: 0005_bonus_unique_idempotency
Create Date: 2026-11-27

Totals become NUMERIC(14,2), per-unit prices and costs NUMERIC(14,4). Existing values are rounded to the
column scale first (the application already rounds money to 2 decimals before writing), so the only values
that change are float noise such as 12.299999999999999 -> 12.30.

Before this runs on real data: take a backup (docs/migrations.md), run it on a copy, compare totals with
`python scripts/money_totals.py` before and after. Rollback: `alembic downgrade 0005_bonus_unique_idempotency`
(converts back to FLOAT, values stay as they are) or restore the backup.
"""
from alembic import op
import sqlalchemy as sa

revision = "0006_money_numeric"
down_revision = "0005_bonus_unique_idempotency"
branch_labels = None
depends_on = None

# (table, column, decimal places)
COLUMNS = [
    ("users", "salary", 2),
    ("salary_history", "old_salary", 2),
    ("salary_history", "new_salary", 2),
    ("suppliers", "balance_due", 2),
    ("purchase_orders", "total_amount", 2),
    ("purchase_orders", "paid_amount", 2),
    ("supplier_payments", "amount", 2),
    ("supplier_credit_notes", "amount", 2),
    ("supplier_credit_notes", "applied_amount", 2),
    ("expenses", "amount", 2),
    ("payroll_bonuses", "amount", 2),
    ("shifts", "opening_cash", 2),
    ("shifts", "expected_cash", 2),
    ("shifts", "counted_cash", 2),
    ("shifts", "difference", 2),
    ("shift_handovers", "counted_cash", 2),
    ("shift_handovers", "expected_cash", 2),
    ("shift_handovers", "difference", 2),
    ("employee_advances", "amount", 2),
    ("advance_installments", "amount", 2),
    ("cash_out_requests", "amount", 2),
]


def _existing(bind):
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    return {(t, c, s) for t, c, s in COLUMNS if t in tables and c in {x["name"] for x in insp.get_columns(t)}}


def _convert(to_numeric: bool) -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    cols = _existing(bind)
    by_table: dict[str, list] = {}
    for t, c, s in sorted(cols):
        by_table.setdefault(t, []).append((c, s))
    for table, items in by_table.items():
        if to_numeric:
            for c, s in items:
                # Refuse values NUMERIC(14,x) cannot hold instead of failing half way.
                if is_pg:
                    bad = bind.execute(sa.text(f'SELECT count(*) FROM "{table}" WHERE abs("{c}") >= 1e{14 - s}')).scalar()
                else:
                    bad = bind.execute(sa.text(f'SELECT count(*) FROM "{table}" WHERE abs("{c}") >= 1e{14 - s}')).scalar()
                if bad:
                    raise RuntimeError(f"{table}.{c}: {bad} value(s) too large for NUMERIC(14,{s}); fix the data first")
                if is_pg:
                    bind.execute(sa.text(f'UPDATE "{table}" SET "{c}" = ROUND("{c}"::numeric, {s}) WHERE "{c}" IS NOT NULL'))
                else:
                    bind.execute(sa.text(f'UPDATE "{table}" SET "{c}" = ROUND("{c}", {s}) WHERE "{c}" IS NOT NULL'))
        if is_pg:
            # one ALTER per table, the USING clause makes the conversion explicit in both directions
            parts = []
            for c, s in items:
                if to_numeric:
                    parts.append(f'ALTER COLUMN "{c}" TYPE NUMERIC(14,{s}) USING "{c}"::numeric(14,{s})')
                else:
                    parts.append(f'ALTER COLUMN "{c}" TYPE DOUBLE PRECISION USING "{c}"::double precision')
            bind.execute(sa.text(f'ALTER TABLE "{table}" ' + ", ".join(parts)))
        else:
            with op.batch_alter_table(table) as bop:
                for c, s in items:
                    if to_numeric:
                        bop.alter_column(c, type_=sa.Numeric(14, s, asdecimal=False), existing_type=sa.Float())
                    else:
                        bop.alter_column(c, type_=sa.Float(), existing_type=sa.Numeric(14, s, asdecimal=False))


def upgrade() -> None:
    _convert(True)


def downgrade() -> None:
    _convert(False)
