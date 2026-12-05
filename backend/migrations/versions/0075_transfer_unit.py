"""A stock transfer says what its quantity counts: boxes or tablets.

A transfer used to move whole boxes only, so `stock_transfers.quantity` was always boxes and the column did not say so.
A lot whose boxes are all opened still holds tablets, and a branch may need to send them to another branch - a
transfer of those tablets writes a quantity that counts tablets, the same column, a different unit.

This adds `unit`, defaulting to 'box' so every existing transfer keeps its meaning.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0077_employer_insurance` drops the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0075_transfer_unit"
down_revision = "0077_employer_insurance"
branch_labels = None
depends_on = None


def _have(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("stock_transfers")}


def upgrade() -> None:
    if "unit" not in _have(op.get_bind()):
        op.add_column("stock_transfers", sa.Column("unit", sa.String(10), nullable=False, server_default="box"))


def downgrade() -> None:
    if "unit" in _have(op.get_bind()):
        op.drop_column("stock_transfers", "unit")
