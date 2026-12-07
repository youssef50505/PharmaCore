"""A held shelf correction keeps the movement it was (#1803).

The adjustment tab asked the owner's approval in the UI while the API applied the change: a pharmacist could zero a
3,000.00 lot alone. The server now holds an over-limit adjustment as a one-line stock count waiting for approval, so
the approval has to know which adjustment it is applying - a damage written off stays a damage, a typed-in gain stays
a gain. Booked as a stocktake, both would land in the counted bucket and the loss reports would read them as a
recount.

The column is nullable: every count that existed before this revision is a real count, and NULL is exactly what it
means.

Rollback: dropping the column loses only which held corrections were adjustments; their counts, lines, approval
trail and the movements they booked all stay. `alembic downgrade 0085_line_tax_treatment` is safe for that reason.
"""
from alembic import op
import sqlalchemy as sa

revision = "0086_stock_count_adjustment_type"
down_revision = "0085_line_tax_treatment"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "stock_counts" not in set(sa.inspect(bind).get_table_names()):
        return
    if "adjustment_type" not in _columns(bind, "stock_counts"):
        op.add_column("stock_counts", sa.Column("adjustment_type", sa.String(20), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "stock_counts" in set(sa.inspect(bind).get_table_names()) and "adjustment_type" in _columns(bind, "stock_counts"):
        op.drop_column("stock_counts", "adjustment_type")
