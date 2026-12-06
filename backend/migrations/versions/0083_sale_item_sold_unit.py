"""A sale line keeps the unit the cashier rang.

Revision ID: 0083_sale_item_sold_unit
Revises: 0082_return_request_sale
Create Date: 2026-12-06

A strip sale was stored only in tablets, so the printed slip read `12 tablets | 1.52 | 18.25`: it did not multiply out
(12 x 1.52 = 18.24) and it never said the customer bought one strip. The line now records the unit that was rung
(box, strip or tablet), the quantity in that unit and the price per that unit, beside the tablet basis that stock and
returns already use. The tablet basis is untouched, so nothing about stock, cost or returns changes.

Existing rows keep NULL, which means "not recorded": the receipt prints them exactly as it did before. Nothing is
deleted or recalculated.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0082_return_request_sale` drops the three columns and leaves the data as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0083_sale_item_sold_unit"
down_revision = "0082_return_request_sale"
branch_labels = None
depends_on = None

COLUMNS = (
    ("sold_unit", sa.String(10)),
    ("sold_quantity", sa.Numeric(10, 3, asdecimal=False)),
    ("sold_unit_price", sa.Numeric(14, 4, asdecimal=False)),
)


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("sale_items")}


def upgrade() -> None:
    bind = op.get_bind()
    if "sale_items" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    for name, kind in COLUMNS:
        if name not in have:
            op.add_column("sale_items", sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "sale_items" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    for name, _ in COLUMNS:
        if name in have:
            # plain DROP COLUMN: a batch rebuild of sale_items reflects the whole schema and trips over the
            # unrelated tables other revisions rebuilt (see 0064 for the same choice)
            op.drop_column("sale_items", name)
