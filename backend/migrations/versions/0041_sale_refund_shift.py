"""A whole-invoice refund comes out of the drawer that handed the money back.

Revision ID: 0041_sale_refund_shift
Revises: 0040_drawer_expenses
Create Date: 2026-11-30

0039 and 0040 tagged sales, returns, expenses and customer payments with the drawer the money moved through.
A whole-invoice refund (`POST /api/sales/{id}/refund`) was still counted in the drawer that made the sale, so a
branch with two drawers open at once closed one drawer over by the refund and the other one short by it. The
sale now records the drawer that paid the refund in `sales.refund_shift_id`; the drawer that made the sale keeps
counting the cash it took in, and the drawer that handed it back counts the money out.

Rows refunded before this stay NULL and keep the old rule (counted in the drawer that made the sale), so a closed
shift still reports the figures it was closed on. Nothing is deleted or recomputed. Rollback:
`alembic downgrade 0040_drawer_expenses` drops the column and its index.
"""
from alembic import op
import sqlalchemy as sa

revision = "0041_sale_refund_shift"
down_revision = "0040_drawer_expenses"
branch_labels = None
depends_on = None

TABLE = "sales"


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}


def _indexes(bind) -> set:
    return {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if "refund_shift_id" not in _columns(bind):
        # plain column, no FK: SQLite cannot add a foreign key without rebuilding the table (see 0039)
        op.add_column(TABLE, sa.Column("refund_shift_id", sa.Integer, nullable=True))
        op.create_index(f"ix_{TABLE}_refund_shift_id", TABLE, ["refund_shift_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if "refund_shift_id" in _columns(bind):
        if f"ix_{TABLE}_refund_shift_id" in _indexes(bind):
            op.drop_index(f"ix_{TABLE}_refund_shift_id", table_name=TABLE)
        with op.batch_alter_table(TABLE) as batch:  # batch: SQLite can only drop a column by rebuilding
            batch.drop_column("refund_shift_id")
