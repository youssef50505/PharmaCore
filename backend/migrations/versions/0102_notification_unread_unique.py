"""One unread alert per (branch, dedupe_key), enforced in the database.

`_upsert` read and then wrote: two workers scanning at the same moment both saw no unread row for an alert and both
wrote it, so every alert was stored twice per scan cycle. Measured on the demo data: 6 notifications after the seed,
12 after one screen looked at the bell, and two concurrent workers produced 5 duplicate groups in one round (#2423).

The key is `dedupe_key`, a column the producers fill: an alert that must tell two cases apart - a failed login for
`admin` and one for `sara` are two things to look at - passes a key of its own, so the index refuses the repeat and
keeps the information. A producer that does not name one gets `category:title`, which is the older rule.

The index covers UNREAD rows only: an alert that was read and is still true is raised again, which is the behaviour
`_upsert` already has, and a plain unique index would refuse that new row instead of allowing it.

Existing rows get a NULL key, and NULL keys never collide, so the index goes on over them: no row is deleted here, and
the duplicates a shop already has stay as they are until someone reads them.

Idempotent: the column is added only when missing, `IF NOT EXISTS` on the index, and the old index is dropped by name.
Rollback: `alembic downgrade 0100_return_request_value` drops the index and the column; the older index is not put
back, because the rows it would have refused are already there.

Chained from `0100_return_request_value`, the head of main when this was written, so the branch runs green on its own.
If #1981 (revision `0101_settlement_reversal`) merges first, set `down_revision = "0101_settlement_reversal"` on the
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
    insp = sa.inspect(bind)
    if "dedupe_key" not in {c["name"] for c in insp.get_columns("notifications")}:
        op.add_column("notifications", sa.Column("dedupe_key", sa.String(length=200), nullable=True))
    # the first shape of this index keyed on (category, title, branch): it swallowed the account out of a failed-login
    # alert, so it is replaced rather than kept beside the new one
    if NAME in {i["name"] for i in sa.inspect(bind).get_indexes("notifications")}:
        op.drop_index(NAME, table_name="notifications")
    # a boolean column spells its false differently in each dialect, and the partial index needs the literal
    where = "is_read = false" if bind.dialect.name == "postgresql" else "is_read = 0"
    op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {NAME} ON notifications (coalesce(branch_id, -1), dedupe_key) WHERE {where}")


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {NAME}")
    bind = op.get_bind()
    if "dedupe_key" in {c["name"] for c in sa.inspect(bind).get_columns("notifications")}:
        op.drop_column("notifications", "dedupe_key")
