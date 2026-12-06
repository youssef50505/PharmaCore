"""A customer's number is kept as digits, in one shape, and one family may share it.

Two things were wrong with the number on a customer card. It was compared by re-reading every customer row and
normalising in Python, so "0100 555 0101", "+20 0100 555 0101" and "0020 100 555 0101" could be three cards for
one line - and the unique index on the raw string made the opposite mistake impossible to fix: a father and his
son who give the pharmacy the same number could not both be customers.

This adds `customers.phone_key` (the number as digits, one shape, indexed for the lookup, not unique) and drops
the unique constraint from `customers.phone`, leaving a plain index for the search.

Idempotent: an existing column or index is left alone, and the backfill only fills empty keys.
Rollback: `alembic downgrade 0079_perm_deny_by` drops the column and restores the unique index.
"""
from alembic import op
import sqlalchemy as sa

# The one normaliser, imported rather than copied: a second copy is how a backfill and the service drift apart,
# and a drifted backfill stores a key the service never looks for. `app.shared.search.phone_key` is the function
# the model's before_insert/before_update listener and the customer lookup both use.
from app.shared.search import phone_key

revision = "0080_customer_phone_key"
down_revision = "0079_perm_deny_by"
branch_labels = None
depends_on = None


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("customers")}


def _indexes(bind) -> dict:
    return {i["name"]: i for i in sa.inspect(bind).get_indexes("customers")}


def upgrade() -> None:
    bind = op.get_bind()
    if "phone_key" not in _columns(bind):
        op.add_column("customers", sa.Column("phone_key", sa.String(40), nullable=False, server_default=""))

    rows = bind.execute(sa.text("SELECT id, phone FROM customers")).fetchall()
    for cid, phone in rows:
        key = phone_key(phone)
        if key:
            bind.execute(sa.text("UPDATE customers SET phone_key = :k WHERE id = :i AND (phone_key IS NULL OR phone_key = '')"),
                         {"k": key, "i": cid})

    indexes = _indexes(bind)
    existing = indexes.get("ix_customers_phone")
    if existing is not None:
        op.drop_index("ix_customers_phone", table_name="customers")
    op.create_index("ix_customers_phone", "customers", ["phone"])  # not unique: a family shares one line
    if "ix_customers_phone_key" not in indexes:
        op.create_index("ix_customers_phone_key", "customers", ["phone_key"])


def downgrade() -> None:
    bind = op.get_bind()
    indexes = _indexes(bind)
    if "ix_customers_phone_key" in indexes:
        op.drop_index("ix_customers_phone_key", table_name="customers")
    if "phone_key" in _columns(bind):
        op.drop_column("customers", "phone_key")
    if "ix_customers_phone" in indexes:
        op.drop_index("ix_customers_phone", table_name="customers")
    op.create_index("ix_customers_phone", "customers", ["phone"], unique=True)
