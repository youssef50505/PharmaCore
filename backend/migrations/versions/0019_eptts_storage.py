"""EPTTS storage: sale_item_serials and eptts_events.

Revision ID: 0019_eptts_storage
Revises: 0018_eta_outbox
Create Date: 2026-11-28

Idempotent upgrade/downgrade.
"""
from alembic import op
import sqlalchemy as sa

revision = "0019_eptts_storage"
down_revision = "0018_eta_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table("sale_item_serials"):
        op.create_table(
            "sale_item_serials",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("sale_id", sa.Integer(), sa.ForeignKey("sales.id"), nullable=False),
            sa.Column("sale_item_id", sa.Integer(), sa.ForeignKey("sale_items.id"), nullable=True),
            sa.Column("medicine_id", sa.Integer(), sa.ForeignKey("medicines.id"), nullable=True),
            sa.Column("gtin", sa.String(14), nullable=False),
            sa.Column("serial", sa.String(20), nullable=False),
            sa.Column("batch", sa.String(20), nullable=False),
            sa.Column("expiry", sa.Date(), nullable=True),
            sa.Column("units_sold", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(12), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_sale_item_serials_id", "sale_item_serials", ["id"])
        op.create_index("ix_sale_item_serials_sale_id", "sale_item_serials", ["sale_id"])
        op.create_index("ix_sale_item_serials_sale_item_id", "sale_item_serials", ["sale_item_id"])
        op.create_index("ix_sale_item_serials_medicine_id", "sale_item_serials", ["medicine_id"])
        op.create_index("ix_sale_item_serials_pack", "sale_item_serials", ["gtin", "serial"])
    if not insp.has_table("eptts_events"):
        op.create_table(
            "eptts_events",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("event_type", sa.String(12), nullable=False),
            sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("sale_id", sa.Integer(), sa.ForeignKey("sales.id"), nullable=True),
            sa.Column("gtin", sa.String(14), nullable=False),
            sa.Column("serial", sa.String(20), nullable=False),
            sa.Column("batch", sa.String(20), nullable=False),
            sa.Column("units", sa.Integer(), nullable=False),
            sa.Column("occurred_at", sa.DateTime(), nullable=True),
            sa.Column("status", sa.String(12), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("last_error", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_eptts_events_id", "eptts_events", ["id"])
        op.create_index("ix_eptts_events_branch_id", "eptts_events", ["branch_id"])
        op.create_index("ix_eptts_events_sale_id", "eptts_events", ["sale_id"])
        op.create_index("ix_eptts_events_status", "eptts_events", ["status"])
        op.create_index("ix_eptts_events_status_created", "eptts_events", ["status", "created_at"])


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    for t in ("eptts_events", "sale_item_serials"):
        if insp.has_table(t):
            op.drop_table(t)
