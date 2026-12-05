"""A stand-alone return above the owner's approval limit waits as a request.

Returns above `cash_out_approval_threshold` are the owner's alone (#1249), which left a pharmacist with a large
legitimate return no way to escalate. This table is that escalation: the till records the return as a pending
request, and the owner approves or rejects it. Nothing pending touches stock, cash or the day's figures.

Revision ID: 0071_return_approval_requests
Revises: 0069_user_allowance
Create Date: 2026-12-05

Rollback: `alembic downgrade 0069_user_allowance` drops the table; no existing row depends on it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0071_return_approval_requests"
down_revision = "0069_user_allowance"
branch_labels = None
depends_on = None


def _tables(bind) -> set:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if "return_approval_requests" in _tables(bind):
        return
    op.create_table(
        "return_approval_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id"), nullable=False),
        sa.Column("refund_method", sa.String(length=40), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("lines", sa.Text(), nullable=False),
        sa.Column("total", sa.Numeric(14, 2, asdecimal=False), nullable=False),
        sa.Column("requested_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=True),
        sa.Column("decided_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_note", sa.String(length=255), nullable=True),
        sa.Column("sale_return_id", sa.Integer(), sa.ForeignKey("sale_returns.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    # the model declares these four; create_table's index=True would double the first three
    for name, column in (("ix_return_approval_requests_id", "id"),
                         ("ix_return_approval_requests_branch_id", "branch_id"),
                         ("ix_return_approval_requests_status", "status"),
                         ("ix_return_approval_requests_created_at", "created_at")):
        op.create_index(name, "return_approval_requests", [column])


def downgrade() -> None:
    bind = op.get_bind()
    if "return_approval_requests" in _tables(bind):
        op.drop_table("return_approval_requests")
