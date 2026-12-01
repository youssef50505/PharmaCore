"""One active batch (number and expiry) per medicine and branch.

Revision ID: 0045_batch_active_unique
Revises: 0044_delivery_cash
Create Date: 2026-12-01

Adding a batch checked for a duplicate and then inserted it, with no lock and no database guard. Two terminals
adding the same batch at the same moment both passed the check, and the stock was counted twice. The service now
takes the medicines write lock around the check and the insert; this index is the backstop that makes a duplicate
active batch impossible even if a new code path forgets the lock.

Rows that already share an active batch number and expiry are NOT touched: this revision stops with a message listing them,
so the pharmacy can decide which row is real. Rollback: `alembic downgrade 0044_delivery_cash` drops the index
and changes no data.
"""
from alembic import op
import sqlalchemy as sa

revision = "0045_batch_active_unique"
down_revision = "0044_delivery_cash"
branch_labels = None
depends_on = None

TABLE = "medicine_batches"
INDEX = "uq_batch_active_number"


def _index_names(bind) -> set:
    return {i["name"] for i in sa.inspect(bind).get_indexes(TABLE)}


def _duplicates(bind) -> list:
    sql = (
        f"SELECT medicine_id, branch_id, batch_number, expiry_date, COUNT(*) AS n FROM {TABLE} "
        "WHERE status = 'active' GROUP BY medicine_id, branch_id, batch_number, expiry_date HAVING COUNT(*) > 1 "
        "ORDER BY n DESC"
    )
    return list(bind.execute(sa.text(sql)))


def upgrade() -> None:
    bind = op.get_bind()
    if INDEX in _index_names(bind):
        return
    dupes = _duplicates(bind)
    if dupes:
        listing = "; ".join(f"medicine {r[0]} branch {r[1]} batch {r[2]!r} x{r[4]}" for r in dupes[:20])
        raise RuntimeError(
            "Cannot add the unique active-batch index: these rows already share an active batch number and expiry: "
            f"{listing}. Resolve them (merge or dispose the wrong row) and run the migration again. "
            "No row was changed or deleted."
        )
    op.create_index(INDEX, TABLE, ["medicine_id", "branch_id", "batch_number", "expiry_date"], unique=True,
                    postgresql_where=sa.text("status = 'active'"), sqlite_where=sa.text("status = 'active'"))


def downgrade() -> None:
    bind = op.get_bind()
    if INDEX in _index_names(bind):
        op.drop_index(INDEX, table_name=TABLE)
