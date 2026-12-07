"""A refunded invoice carries the day it was refunded (#2154).

The revision id is numbered at merge, one above main's head (0087_sale_return_tax_amount), so it never chains onto
another open pull request. 0088 is held by #2233 and 0089 by #2240, so this one sits on 0090 and touches neither:
`down_revision` stays main's head (0087_sale_return_tax_amount) until the merge, when it re-points to whatever the head
is then - it is never chained onto a revision id that only exists on another open pull request.

Before this revision a refunded invoice had no day of its own: the reports fell back to the day of the sale, so a
sale from November refunded in December was booked in November, and a closed month was rewritten after its return had
been filed. `refunded_at` is the invoice's own answer to "when did the money go back", written in the same
transaction as the status flip.

Existing rows are backfilled from the first REFUND stock movement behind each invoice - the same movement the reports
already read. An invoice refunded with no movement and no date stays NULL: its day is unknown, and the reports count
it under `refunds_without_a_day` instead of placing it on the sale day. The upgrade prints how many rows are still
NULL so the number is on the record rather than discovered later.

Rollback always succeeds: `alembic downgrade 0087_sale_return_tax_amount` drops the index and the column, whatever
rows exist. A rollback that can refuse turns a small deploy problem into a stop, and the drop loses nothing that cannot
be rebuilt - a refund's real day lives in its REFUND stock movement, and an invoice with no movement has no day to
lose (it is the unknown the reports count). Downgrading returns the reports to the old behaviour: undated refunds read
as the sale day again until this revision is re-applied, and re-applying rebuilds every date the movements can
prove.
"""
from alembic import op
import sqlalchemy as sa

revision = "0090_sale_refunded_at"
down_revision = "0087_sale_return_tax_amount"
branch_labels = None
depends_on = None

INDEX = "ix_sales_refunded_at"


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _has_index(bind, table: str, name: str) -> bool:
    return any(i["name"] == name for i in sa.inspect(bind).get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "sales" not in tables:
        return
    if "refunded_at" not in _columns(bind, "sales"):
        op.add_column("sales", sa.Column("refunded_at", sa.DateTime(), nullable=True))
    if not _has_index(bind, "sales", INDEX):
        op.create_index(INDEX, "sales", ["refunded_at"])

    if "stock_movements" in tables:
        # the first REFUND movement behind each invoice: the day the reports already used when one existed
        bind.execute(sa.text(
            "UPDATE sales SET refunded_at = ("
            "  SELECT MIN(sm.created_at) FROM stock_movements sm"
            "  WHERE sm.reference_type = 'REFUND' AND sm.reference_id = sales.id"
            ") WHERE sales.status = 'refunded' AND sales.refunded_at IS NULL"
        ))

    still_undated = bind.execute(sa.text(
        "SELECT COUNT(*) FROM sales WHERE status = 'refunded' AND refunded_at IS NULL"
    )).scalar() or 0
    print(f"[0090_sale_refunded_at] refunded invoices with no day to place them on: {still_undated}")


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "sales" not in tables or "refunded_at" not in _columns(bind, "sales"):
        return
    # no refusal: the day a refund happened is not lost, it is rebuilt from the REFUND movement on the next upgrade
    if _has_index(bind, "sales", INDEX):
        op.drop_index(INDEX, table_name="sales")
    op.drop_column("sales", "refunded_at")
