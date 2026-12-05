"""Sale lines record the pack they were sold under.

Revision ID: 0066_sale_item_pack_snapshot
Revises: 0065_controlled_since
Create Date: 2026-12-05

A return's money side is a share of the tablets the invoice line stands for, and that divisor used to be read from
the medicine as it is today. Correcting a pack size (a supplier changes the pack, or a wrong one is fixed) then
repriced every invoice already closed: a 30.00 box of three strips refunded 6.00 for one strip instead of 10.00,
and 18.00 for the whole box instead of 30.00.

The pack is now recorded on the line when it is sold, so a return is priced on what the customer actually bought.
Existing rows keep 0, which means "not recorded": a return on those falls back to the medicine's current pack,
exactly as before this revision. Nothing is deleted or recalculated.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0065_controlled_since` drops both columns and leaves the data as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0066_sale_item_pack_snapshot"
down_revision = "0065_controlled_since"
branch_labels = None
depends_on = None

COLUMNS = ("tablets_per_box", "tablets_per_strip")


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("sale_items")}


def upgrade() -> None:
    bind = op.get_bind()
    if "sale_items" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    for name in COLUMNS:
        if name not in have:
            op.add_column("sale_items", sa.Column(name, sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    bind = op.get_bind()
    if "sale_items" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    for name in COLUMNS:
        if name in have:
            # plain DROP COLUMN: a batch rebuild of sale_items reflects the whole schema and trips over the
            # unrelated tables other revisions rebuilt (see 0064 for the same choice)
            op.drop_column("sale_items", name)
