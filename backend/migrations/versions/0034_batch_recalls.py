"""Batch recalls: batch_recalls and batch_recall_items.

Revision ID: 0034_batch_recalls
Revises: 0033_supplier_prices
Create Date: 2026-11-30

Two new tables. No existing data is changed; a recalled batch uses the new batch status value 'recalled' (the column
is free text). Rollback: `alembic downgrade 0033_supplier_prices` drops the tables; batches still marked 'recalled'
stay quarantined, so close or release open recalls first. Idempotent: skips tables that exist.
"""
from alembic import op
import sqlalchemy as sa

revision = "0034_batch_recalls"
down_revision = "0033_supplier_prices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if "batch_recalls" not in names:
        op.create_table(
            "batch_recalls",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("medicine_id", sa.Integer, sa.ForeignKey("medicines.id"), nullable=False),
            sa.Column("batch_number", sa.String(80), nullable=False),
            sa.Column("reason", sa.String(255), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="open"),
            sa.Column("close_action", sa.String(20), nullable=True),
            sa.Column("created_by", sa.Integer, nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=True),
            sa.Column("closed_by", sa.Integer, nullable=True),
            sa.Column("closed_at", sa.DateTime, nullable=True),
        )
        op.create_index("ix_batch_recalls_id", "batch_recalls", ["id"])
        op.create_index("ix_batch_recalls_medicine_id", "batch_recalls", ["medicine_id"])
        op.create_index("ix_batch_recalls_batch_number", "batch_recalls", ["batch_number"])
    if "batch_recall_items" not in names:
        op.create_table(
            "batch_recall_items",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("recall_id", sa.Integer, sa.ForeignKey("batch_recalls.id", ondelete="CASCADE"), nullable=False),
            sa.Column("batch_id", sa.Integer, sa.ForeignKey("medicine_batches.id"), nullable=False),
            sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("quantity", sa.Integer, nullable=False, server_default="0"),
        )
        op.create_index("ix_batch_recall_items_id", "batch_recall_items", ["id"])
        op.create_index("ix_batch_recall_items_recall_id", "batch_recall_items", ["recall_id"])


def downgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    for t in ("batch_recall_items", "batch_recalls"):
        if t in names:
            op.drop_table(t)
