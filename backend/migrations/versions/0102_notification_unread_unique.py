"""One unread alert per (category, title, branch), enforced in the database.

`_upsert` read and then wrote: two workers scanning at the same moment both saw no unread row for an alert and both
wrote it, so every alert was stored twice per scan cycle. Measured on the demo data: 6 notifications after the seed,
12 after one screen looked at the bell, and two concurrent workers produced 5 duplicate groups in one round (#2423).

The duplicates already in a shop's database are cleaned first - the oldest unread row of each group is kept and the
newer copies go - because the index cannot be created over them.

The index covers UNREAD rows only: an alert that was read and is still true is raised again, which is the behaviour
`_upsert` already has, and a plain unique index would refuse that new row instead of allowing it.

Idempotent: `IF NOT EXISTS` on the index, and the delete is a no-op once the index is there.
Rollback: `alembic downgrade 0100_return_request_value` drops the index. The deleted rows are not restored - they were
copies of the row that is kept.

Chained from `0100_return_request_value`, the head of main when this was written, so the branch runs green on its own.
If #1981 (revision `0101_settlement_reversal`) merges first, set `down_revision = "0100_return_request_value"` on the
rebase: one line, and the two heads are one again.
"""
from alembic import op
import sqlalchemy as sa

revision = "0102_notification_unread_unique"
down_revision = "0100_return_request_value"
branch_labels = None
depends_on = None

NAME = "ux_notifications_unread_alert"


def upgrade() -> None:
    bind = op.get_bind()
    t = sa.table("notifications", sa.column("id", sa.Integer), sa.column("category", sa.String),
                 sa.column("title_en", sa.String), sa.column("branch_id", sa.Integer), sa.column("is_read", sa.Boolean))
    keep = (sa.select(sa.func.min(t.c.id))
            .where(t.c.is_read == sa.false())
            .group_by(t.c.category, t.c.title_en, sa.func.coalesce(t.c.branch_id, -1)))
    op.execute(t.delete().where(t.c.is_read == sa.false(), t.c.id.notin_(keep)))
    # a boolean column spells its false differently in each dialect, and the partial index needs the literal
    where = "is_read = false" if bind.dialect.name == "postgresql" else "is_read = 0"
    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {NAME} ON notifications (category, title_en, coalesce(branch_id, -1)) WHERE {where}")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {NAME}")
