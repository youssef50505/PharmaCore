"""Cash a delivery driver collects at the door only reaches a drawer when he hands it over.

Revision ID: 0044_delivery_cash
Revises: 0043_return_idempotency
Create Date: 2026-11-30

Owner answer relayed through the main agent (30 Nov 2026): the driver collects the cash at the door, so a delivery invoice is not
drawer cash at sale time. The sale records that (`sales.cash_at_door`) and the money enters a drawer only through
a remittance (`delivery_remittances`), which is counted in that drawer's expected cash like a debt collection.

Rows written before this have `cash_at_door` false, so every existing invoice keeps counting exactly as it did.
Nothing is deleted or recomputed. Rollback: `alembic downgrade 0043_return_idempotency` drops the table, the
column and its index.
"""
from alembic import op
import sqlalchemy as sa

revision = "0044_delivery_cash"
down_revision = "0043_return_idempotency"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _tables(bind) -> set:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if "cash_at_door" not in _columns(bind, "sales"):
        # plain column, no FK: SQLite cannot add a foreign key without rebuilding the table (see 0039)
        op.add_column("sales", sa.Column("cash_at_door", sa.Boolean, nullable=False, server_default="0"))
    if "delivery_remittances" not in _tables(bind):
        op.create_table(
            "delivery_remittances",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("sale_id", sa.Integer, sa.ForeignKey("sales.id", ondelete="CASCADE"), nullable=False),
            sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("shift_id", sa.Integer, nullable=True),  # the drawer that took the cash (no FK: see 0039)
            sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
            sa.Column("amount", sa.Numeric(14, 2), nullable=False),
            sa.Column("note", sa.String(255), nullable=True),
            sa.Column("idempotency_key", sa.String(120), nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=True),
        )
        op.create_index("ix_delivery_remittances_id", "delivery_remittances", ["id"])
        op.create_index("ix_delivery_remittances_sale_id", "delivery_remittances", ["sale_id"])
        op.create_index("ix_delivery_remittances_branch_id", "delivery_remittances", ["branch_id"])
        op.create_index("ix_delivery_remittances_shift_id", "delivery_remittances", ["shift_id"])
        op.create_index("ix_delivery_remittances_idempotency_key", "delivery_remittances", ["idempotency_key"], unique=True)
        op.create_index("ix_delivery_remittances_created_at", "delivery_remittances", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "delivery_remittances" in _tables(bind):
        op.drop_table("delivery_remittances")
    if "cash_at_door" in _columns(bind, "sales"):
        with op.batch_alter_table("sales") as batch:  # batch: SQLite can only drop a column by rebuilding
            batch.drop_column("cash_at_door")
