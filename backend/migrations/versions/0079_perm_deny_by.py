"""Who placed each permission deny.

`users.perm_deny` is a plain list of keys, so nothing recorded which account put a deny there. A manager holding
`manage_staff` could therefore send `deny: []` and erase a deny the owner had set on a staff account (#1377).
`perm_deny_by` holds {key: user id} next to the list so the service can refuse a non-owner removing a deny he did
not place himself. Existing rows get NULL, which reads as "no manager placed this deny", so only the owner can clear
what is already there.

Rollback: `alembic downgrade 0078_statutory_settlements` drops the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0079_perm_deny_by"
down_revision = "0078_statutory_settlements"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "users" not in set(sa.inspect(bind).get_table_names()):
        return
    if "perm_deny_by" in _columns(bind, "users"):
        return
    op.add_column("users", sa.Column("perm_deny_by", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "users" in set(sa.inspect(bind).get_table_names()) and "perm_deny_by" in _columns(bind, "users"):
        op.drop_column("users", "perm_deny_by")
