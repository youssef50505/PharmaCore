"""Scan-based stock counts: stock_counts and stock_count_lines.

Revision ID: 0037_stock_counts
Revises: 0036_insurance_accounts
Create Date: 2026-11-30

Two new tables. No existing data is changed. Rollback: `alembic downgrade 0036_insurance_accounts` drops them (open
counts are lost; applied stocktakes keep their own tables). Idempotent: skips tables that exist.
"""
from alembic import op
import sqlalchemy as sa

revision = "0037_stock_counts"
down_revision = "0036_insurance_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if "stock_counts" not in names:
        op.create_table(
            "stock_counts",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
            sa.Column("note", sa.String(255), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="open"),
            sa.Column("created_at", sa.DateTime, nullable=True),
            sa.Column("applied_at", sa.DateTime, nullable=True),
            sa.Column("stocktake_session_id", sa.Integer, nullable=True),
        )
        op.create_index("ix_stock_counts_id", "stock_counts", ["id"])
        op.create_index("ix_stock_counts_branch_id", "stock_counts", ["branch_id"])
    if "stock_count_lines" not in names:
        op.create_table(
            "stock_count_lines",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("count_id", sa.Integer, sa.ForeignKey("stock_counts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("batch_id", sa.Integer, sa.ForeignKey("medicine_batches.id"), nullable=False),
            sa.Column("counted_quantity", sa.Integer, nullable=False, server_default="0"),
            sa.Column("system_snapshot", sa.Integer, nullable=False, server_default="0"),
            sa.UniqueConstraint("count_id", "batch_id", name="uq_stock_count_line_batch"),
        )
        op.create_index("ix_stock_count_lines_id", "stock_count_lines", ["id"])
        op.create_index("ix_stock_count_lines_count_id", "stock_count_lines", ["count_id"])


def downgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    for t in ("stock_count_lines", "stock_counts"):
        if t in names:
            op.drop_table(t)
