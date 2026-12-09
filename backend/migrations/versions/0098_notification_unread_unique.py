"""An unread alert exists once in the database (#2423).

`_upsert` read the notifications table and then inserted, so two workers scanning at the same moment both saw no
alert and both wrote one: every alert was stored once per worker, and the dashboard counter and the exported report
printed it twice. The service now inserts under this index, but the index cannot be created over the rows that are
already duplicated, so the duplicates are collapsed first - keeping the newest row of each group, the one whose
message the last scan wrote.

Read-only rows are untouched: the predicate covers unread alerts only, because a read alert may legitimately be
raised again by a later scan. It covers the alert-rule categories only (low stock, expiry, payables, shift
difference, opening stock): those are the rows the scan writes, and the rows that were stored once per worker. An
event notification - a failed login naming the username, an automatic check-out naming the person - repeats by
design and its own writer already dedupes it, so folding those into one row per branch would hide the second
person from the owner.

Rollback: dropping the index leaves the rows as they are. It does not delete an alert and does not move money.
"""
from alembic import op
import sqlalchemy as sa

revision = "0098_notification_unread_unique"
down_revision = "0097_return_item_condition"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    false_lit = "false" if bind.dialect.name == "postgresql" else "0"
    # a NULL is_read is an unread alert everywhere else in the code, so it is normalised before the index is built -
    # a partial index does not cover NULLs and those rows would stay outside the guarantee
    op.execute(sa.text(f"UPDATE notifications SET is_read = {false_lit} WHERE is_read IS NULL"))
    cats = "'low_stock','expiry','payables_overdue','shift_difference','opening_stock'"
    op.execute(sa.text(
        "DELETE FROM notifications WHERE is_read = "
        f"{false_lit} AND category IN ({cats}) AND id NOT IN (SELECT MAX(id) FROM notifications WHERE is_read = "
        f"{false_lit} AND category IN ({cats}) GROUP BY category, title_en, coalesce(branch_id, 0))"
    ))
    op.execute(
        # a shop-wide alert has no branch and a unique index treats two NULLs as different, so the branch column is
        # folded to 0 (branch ids start at 1) or the alert the owner sees most would still be stored once per worker
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_unread_alert "
        f"ON notifications (category, title_en, coalesce(branch_id, 0)) "
        f"WHERE is_read = {false_lit} AND category IN ({cats})"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_notifications_unread_alert")
