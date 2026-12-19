"""the two 0091 heads are one history again (#2467, #2474)

Revision ID: 0092_merge_return_heads
Revises: 0091_document_identities, 0091_shift_reopen_counted_cash

Both 0091 migrations were written against 0090 and neither knew about the other, so merging them in either
order leaves two heads and `alembic upgrade head` refuses: a deploy stops at the migration step even though
every test on each branch passed. This revision touches no schema; it only joins the two histories so a
database can be brought to one head again.
"""
revision = "0092_merge_return_heads"
down_revision = ("0091_document_identities", "0091_shift_reopen_counted_cash")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
