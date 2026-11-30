"""Delivery lifecycle: delivery status on sales, delivery events log, driver login link.

Revision ID: 0033_delivery_lifecycle
Revises: 0030_sqlite_value_triggers
Create Date: 2026-11-30

Additive only: new nullable/defaulted columns and one new table. Existing delivery sales keep
delivery_status "" (they were completed before a lifecycle existed); new delivery sales start at
"assigned". Rollback: `alembic downgrade 0030_sqlite_value_triggers` drops the table and columns.
Idempotent: the app also creates the table at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0033_delivery_lifecycle"
down_revision = "0032_transfer_in_transit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    names = set(sa.inspect(bind).get_table_names())

    driver_cols = {c["name"] for c in sa.inspect(bind).get_columns("drivers")}
    if "user_id" not in driver_cols:
        # batch mode: SQLite cannot ALTER a table to add a foreign key, so it copies the table instead
        with op.batch_alter_table("drivers") as batch:
            batch.add_column(sa.Column("user_id", sa.Integer, nullable=True))
            batch.create_foreign_key("fk_drivers_user_id_users", "users", ["user_id"], ["id"], ondelete="SET NULL")
        op.create_index("ix_drivers_user_id", "drivers", ["user_id"])

    sale_cols = {c["name"] for c in sa.inspect(bind).get_columns("sales")}
    if "delivery_status" not in sale_cols:
        op.add_column("sales", sa.Column("delivery_status", sa.String(20), nullable=False, server_default=""))
    if "delivered_at" not in sale_cols:
        op.add_column("sales", sa.Column("delivered_at", sa.DateTime, nullable=True))
    if "delivery_collected" not in sale_cols:
        op.add_column("sales", sa.Column("delivery_collected", sa.Numeric(14, 2), nullable=False, server_default="0"))

    if "delivery_events" not in names:
        op.create_table(
            "delivery_events",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("sale_id", sa.Integer, sa.ForeignKey("sales.id", ondelete="CASCADE"), nullable=False),
            sa.Column("event", sa.String(30), nullable=False),
            sa.Column("actor_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
            sa.Column("driver_id", sa.Integer, sa.ForeignKey("drivers.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("note", sa.String(255), nullable=True),
            sa.Column("amount", sa.Numeric(14, 2), nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=True),
        )
        op.create_index("ix_delivery_events_id", "delivery_events", ["id"])
        op.create_index("ix_delivery_events_sale_id", "delivery_events", ["sale_id"])
        op.create_index("ix_delivery_events_created_at", "delivery_events", ["created_at"])


def downgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if "delivery_events" in names:
        op.drop_index("ix_delivery_events_created_at", table_name="delivery_events")
        op.drop_index("ix_delivery_events_sale_id", table_name="delivery_events")
        op.drop_index("ix_delivery_events_id", table_name="delivery_events")
        op.drop_table("delivery_events")
    with op.batch_alter_table("sales") as batch:
        batch.drop_column("delivery_collected")
        batch.drop_column("delivered_at")
        batch.drop_column("delivery_status")
    op.drop_index("ix_drivers_user_id", table_name="drivers")
    with op.batch_alter_table("drivers") as batch:
        batch.drop_column("user_id")
