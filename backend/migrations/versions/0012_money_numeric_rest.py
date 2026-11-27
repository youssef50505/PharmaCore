"""Money columns, second batch: medicines, stock, purchases, customers, sales and returns. FLOAT to NUMERIC, reversible.

Revision ID: 0012_money_numeric_rest
Revises: 0011_money_numeric
Create Date: 2026-11-27

Totals become NUMERIC(14,2), per-unit prices and costs NUMERIC(14,4). Existing values are rounded to the
column scale first, so the only values that change are float noise such as 12.299999999999999 -> 12.30.
Same method as 0011_money_numeric. A value too large for the column stops the run before anything changes.

Before this runs on real data: take a backup (docs/migrations.md), run it on a copy, compare totals with
`python scripts/money_totals.py` before and after. Rollback: `alembic downgrade 0011_money_numeric`
(converts back to FLOAT, values stay as they are) or restore the backup.
"""
from alembic import op
import sqlalchemy as sa

revision = "0012_money_numeric_rest"
down_revision = "0011_money_numeric"
branch_labels = None
depends_on = None

# (table, column, decimal places)
COLUMNS = [
    ("medicines", "purchase_price", 4),
    ("medicines", "selling_price", 4),
    ("medicine_batches", "purchase_price", 4),
    ("medicine_batches", "selling_price", 4),
    ("stock_movements", "unit_cost", 4),
    ("purchase_order_items", "unit_cost", 4),
    ("customers", "debt_balance", 2),
    ("sales", "wallet_fee", 2),
    ("sales", "subtotal", 2),
    ("sales", "discount_amount", 2),
    ("sales", "tax_amount", 2),
    ("sales", "total_amount", 2),
    ("sales", "total_cost", 2),
    ("sales", "amount_paid", 2),
    ("sales", "change_amount", 2),
    ("sale_items", "unit_price", 4),
    ("sale_items", "unit_cost", 4),
    ("sale_items", "discount_amount", 2),
    ("sale_items", "line_total", 2),
    ("sale_returns", "refund_amount", 2),
    ("sale_return_items", "unit_price", 4),
    ("sale_return_items", "amount", 2),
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
