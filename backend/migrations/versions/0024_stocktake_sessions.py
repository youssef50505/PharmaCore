"""Add stocktake_sessions and stocktake_lines (a record of every applied stock count).

Revision ID: 0024_stocktake_sessions
Revises: 0023_value_check_constraints
Create Date: 2026-11-30

New tables only: no stored data is changed or dropped. Counts applied before this migration keep their stock
movements (type "stocktake") but have no session. Rollback: `alembic downgrade 0023_value_check_constraints` drops the two tables.
Idempotent: the app also creates the tables at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0024_stocktake_sessions"
down_revision = "0023_value_check_constraints"
branch_labels = None
depends_on = None


def upgrade() -> None:
    names = set(sa.inspect(op.get_bind()).get_table_names())
    if "stocktake_sessions" not in names:
        op.create_table(
            "stocktake_sessions",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=True),
            sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
            sa.Column("note", sa.String(255), nullable=True),
            sa.Column("lines_counted", sa.Integer, nullable=False, server_default="0"),
            sa.Column("lines_with_variance", sa.Integer, nullable=False, server_default="0"),
            sa.Column("variance_units", sa.Integer, nullable=False, server_default="0"),
            sa.Column("variance_value", sa.Numeric(14, 2), nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=True),
        )
        op.create_index("ix_stocktake_sessions_id", "stocktake_sessions", ["id"])
        op.create_index("ix_stocktake_sessions_branch_id", "stocktake_sessions", ["branch_id"])
        op.create_index("ix_stocktake_sessions_created_at", "stocktake_sessions", ["created_at"])
    if "stocktake_lines" not in names:
        op.create_table(
            "stocktake_lines",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("session_id", sa.Integer, sa.ForeignKey("stocktake_sessions.id", ondelete="CASCADE"), nullable=False),
            sa.Column("batch_id", sa.Integer, sa.ForeignKey("medicine_batches.id"), nullable=False),
            sa.Column("medicine_id", sa.Integer, sa.ForeignKey("medicines.id"), nullable=False),
            sa.Column("system_quantity", sa.Integer, nullable=False),
            sa.Column("counted_quantity", sa.Integer, nullable=False),
            sa.Column("variance", sa.Integer, nullable=False),
            sa.Column("unit_cost", sa.Numeric(14, 4), nullable=True),
            sa.Column("reason", sa.String(255), nullable=True),
        )
        op.create_index("ix_stocktake_lines_id", "stocktake_lines", ["id"])
        op.create_index("ix_stocktake_lines_session_id", "stocktake_lines", ["session_id"])
        op.create_index("ix_stocktake_lines_batch_id", "stocktake_lines", ["batch_id"])
        op.create_index("ix_stocktake_lines_medicine_id", "stocktake_lines", ["medicine_id"])


def downgrade() -> None:
    op.drop_table("stocktake_lines")
    op.drop_table("stocktake_sessions")
