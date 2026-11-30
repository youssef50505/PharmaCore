"""Transfers that travel: stock_transfer_lines plus closed_by and closed_at on stock_transfers.

Revision ID: 0031_transfer_in_transit
Revises: 0030_po_approval
Create Date: 2026-11-30

One new table and two nullable columns. Existing transfers (all 'completed') are untouched. Rollback:
`alembic downgrade 0030_po_approval` drops them; transfers still in transit at that moment would lose their
batch lines, so receive or cancel them first. Idempotent: skips what already exists.
"""
from alembic import op
import sqlalchemy as sa

revision = "0031_transfer_in_transit"
down_revision = "0030_po_approval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    have = {c["name"] for c in insp.get_columns("stock_transfers")}
    with op.batch_alter_table("stock_transfers") as b:
        if "closed_by" not in have:
            b.add_column(sa.Column("closed_by", sa.Integer, nullable=True))
        if "closed_at" not in have:
            b.add_column(sa.Column("closed_at", sa.DateTime, nullable=True))
    if "stock_transfer_lines" not in insp.get_table_names():
        op.create_table(
            "stock_transfer_lines",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("transfer_id", sa.Integer, sa.ForeignKey("stock_transfers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("from_batch_id", sa.Integer, sa.ForeignKey("medicine_batches.id"), nullable=False),
            sa.Column("supplier_id", sa.Integer, nullable=True),
            sa.Column("batch_number", sa.String(80), nullable=True),
            sa.Column("manufacture_date", sa.Date, nullable=True),
            sa.Column("expiry_date", sa.Date, nullable=True),
            sa.Column("quantity", sa.Integer, nullable=False),
            sa.Column("purchase_price", sa.Numeric(14, 4), nullable=True),
            sa.Column("selling_price", sa.Numeric(14, 4), nullable=True),
        )
        op.create_index("ix_stock_transfer_lines_id", "stock_transfer_lines", ["id"])
        op.create_index("ix_stock_transfer_lines_transfer_id", "stock_transfer_lines", ["transfer_id"])


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "stock_transfer_lines" in insp.get_table_names():
        op.drop_table("stock_transfer_lines")
    have = {c["name"] for c in insp.get_columns("stock_transfers")}
    with op.batch_alter_table("stock_transfers") as b:
        for c in ("closed_at", "closed_by"):
            if c in have:
                b.drop_column(c)
