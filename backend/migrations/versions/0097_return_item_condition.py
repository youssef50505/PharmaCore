"""A returned unit records what condition it came back in (#2014).

Every unit a customer brought back was restored to the batch it was sold from and became sellable stock at the same
moment the money was refunded. Measured in the issue on Oplex-N Syrup: 57 available, sold 1 -> 56, returned ->
57, with a `refund` movement, and a syrup the customer had opened at home was indistinguishable from a sealed box.
`sale_return_items` had no column that could say otherwise, so a pharmacist who wanted the unit off the shelf had to
post a separate `damage_loss` adjustment that nothing ties to the return.

The column is nullable with no default, and rows written before this revision keep NULL. Those rows were all
restocked, so every reader treats NULL as `sellable` - the column never invents a condition for a past return.

Rollback: dropping the column loses the recorded condition. It does not move money or change any return.
"""
from alembic import op
import sqlalchemy as sa

revision = "0097_return_item_condition"
down_revision = "0096_eta_outbox_identity_frozen"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("sale_return_items")}
    if "condition" in columns:
        return
    op.add_column("sale_return_items", sa.Column("condition", sa.String(length=20), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("sale_return_items")}
    if "condition" not in columns:
        return
    op.drop_column("sale_return_items", "condition")
