"""Shift corrections: an additive, reasoned adjustment on a closed shift.

Revision ID: 0015_shift_corrections
Revises: 0014_pharmacy_innovations
Create Date: 2026-11-27

The shift's own figures stay immutable; a correction records who adjusted the cash, by how much and why,
so a short or over drawer can be explained without reopening the shift.
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_shift_corrections"
down_revision = "0014_pharmacy_innovations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("shift_corrections"):
        return
    op.create_table(
        "shift_corrections",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("shift_id", sa.Integer(), sa.ForeignKey("shifts.id"), nullable=False),
        sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id"), nullable=False),
        sa.Column("correction_type", sa.String(40), nullable=False, server_default=sa.text("'cash_adjustment'")),
        sa.Column("adjustment_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_shift_corrections_id", "shift_corrections", ["id"])
    op.create_index("ix_shift_corrections_shift_id", "shift_corrections", ["shift_id"])
    op.create_index("ix_shift_corrections_branch_id", "shift_corrections", ["branch_id"])
    op.create_index("ix_shift_corrections_created_at", "shift_corrections", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("shift_corrections"):
        op.drop_table("shift_corrections")
