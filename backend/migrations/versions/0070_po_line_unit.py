"""Purchase-order lines record the unit their quantity is ordered in.

Revision ID: 0070_po_line_unit
Revises: 0069_user_allowance
Create Date: 2026-12-05

A purchase-order line carried a bare quantity. Receiving books it into the batch's box count and a supplier credit
note prices it in boxes, so the number has always meant boxes, but nothing on the line said so: the order screen and
any printed order showed "20" with no unit, and 20 boxes of 20 is not 20 strips of 10.

Every existing row is a box row, so the column defaults to "box" and no data is rewritten.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0069_user_allowance` drops the column and leaves the data as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0070_po_line_unit"
down_revision = "0069_user_allowance"
branch_labels = None
depends_on = None


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("purchase_order_items")}


def upgrade() -> None:
    bind = op.get_bind()
    if "purchase_order_items" not in set(sa.inspect(bind).get_table_names()):
        return
    if "unit" in _columns(bind):
        return
    op.add_column("purchase_order_items",
                  sa.Column("unit", sa.String(length=10), nullable=False, server_default="box"))


def downgrade() -> None:
    bind = op.get_bind()
    if "purchase_order_items" not in set(sa.inspect(bind).get_table_names()):
        return
    if "unit" in _columns(bind):
        op.drop_column("purchase_order_items", "unit")
