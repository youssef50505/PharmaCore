"""ETA e-receipt submission queue: eta_outbox and eta_pos_chain.

Revision ID: 0015_eta_outbox
Revises: 0014_pharmacy_innovations
Create Date: 2026-11-27

Idempotent upgrade/downgrade (checks for the table before creating or dropping it).
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_eta_outbox"
down_revision = "0014_pharmacy_innovations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table("eta_outbox"):
        op.create_table(
            "eta_outbox",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("doc_kind", sa.String(10), nullable=False),
            sa.Column("sale_id", sa.Integer(), sa.ForeignKey("sales.id"), nullable=True),
            sa.Column("return_id", sa.Integer(), sa.ForeignKey("sale_returns.id"), nullable=True),
            sa.Column("pos_serial", sa.String(100), nullable=False),
            sa.Column("receipt_number", sa.String(50), nullable=False),
            sa.Column("uuid", sa.String(64), nullable=True, unique=True),
            sa.Column("previous_uuid", sa.String(64), nullable=False),
            sa.Column("reference_old_uuid", sa.String(64), nullable=False),
            sa.Column("issued_at", sa.DateTime(), nullable=True),
            sa.Column("total_amount", sa.Numeric(14, 2), nullable=True),
            sa.Column("payload", sa.Text(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("next_attempt_at", sa.DateTime(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=False),
            sa.Column("submission_uuid", sa.String(40), nullable=False),
            sa.Column("long_id", sa.String(200), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_eta_outbox_id", "eta_outbox", ["id"])
        op.create_index("ix_eta_outbox_branch_id", "eta_outbox", ["branch_id"])
        op.create_index("ix_eta_outbox_sale_id", "eta_outbox", ["sale_id"])
        op.create_index("ix_eta_outbox_return_id", "eta_outbox", ["return_id"])
        op.create_index("ix_eta_outbox_pos_serial", "eta_outbox", ["pos_serial"])
        op.create_index("ix_eta_outbox_status", "eta_outbox", ["status"])
        op.create_index("ix_eta_outbox_status_next", "eta_outbox", ["status", "next_attempt_at"])
    if not insp.has_table("eta_pos_chain"):
        op.create_table(
            "eta_pos_chain",
            sa.Column("pos_serial", sa.String(100), primary_key=True),
            sa.Column("last_uuid", sa.String(64), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("eta_pos_chain"):
        op.drop_table("eta_pos_chain")
    if insp.has_table("eta_outbox"):
        op.drop_table("eta_outbox")
