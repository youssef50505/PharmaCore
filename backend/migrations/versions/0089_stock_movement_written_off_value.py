"""A stock movement can carry a written-off value without a quantity change.

Revision ID: 0089_stock_movement_written_off_value
Revises: 0084_supplier_credit_note_tax
Create Date: 2026-12-07

A box returned into an expired lot is physically still in the shop until a committee disposes of it, so it keeps its
batch row and its quantity. It can never be sold, though, so its cost has to leave inventory now. The only way to move
money out of 1200 was a quantity movement, and that made the ledger's closing stop counting a unit the shelf still
holds - the shelf-vs-ledger difference then moved by that box for no reason.

This column lets a movement take value out of inventory with quantity_change = 0: the shelf and the closing keep
counting the same units, and 1200/6900 still move by the box's cost.

Existing rows keep NULL: nothing is recalculated and no past month's report changes.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0084_supplier_credit_note_tax` drops the column and leaves the data as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0089_stock_movement_written_off_value"
down_revision = "0084_supplier_credit_note_tax"
branch_labels = None
depends_on = None


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("stock_movements")}


def upgrade() -> None:
    bind = op.get_bind()
    if "stock_movements" not in set(sa.inspect(bind).get_table_names()):
        return
    if "written_off_value" not in _columns(bind):
        op.add_column("stock_movements", sa.Column("written_off_value", sa.Numeric(14, 2, asdecimal=False), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "stock_movements" not in set(sa.inspect(bind).get_table_names()):
        return
    if "written_off_value" in _columns(bind):
        op.drop_column("stock_movements", "written_off_value")
