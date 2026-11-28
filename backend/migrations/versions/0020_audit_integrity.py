"""Audit log tamper evidence: entry_hash column and audit_chain_state table.

Revision ID: 0020_audit_integrity
Revises: 0019_eptts_storage
Create Date: 2026-11-28

Idempotent upgrade/downgrade.
"""
from alembic import op
import sqlalchemy as sa

revision = "0020_audit_integrity"
down_revision = "0019_eptts_storage"
branch_labels = None
depends_on = None

GENESIS = "0" * 64


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("audit_logs"):
        cols = {c["name"] for c in insp.get_columns("audit_logs")}
        if "entry_hash" not in cols:
            op.add_column("audit_logs", sa.Column("entry_hash", sa.String(64), nullable=True))
    if not insp.has_table("audit_chain_state"):
        op.create_table(
            "audit_chain_state",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("tip", sa.String(64), nullable=False),
            sa.Column("updated_at", sa.DateTime(), nullable=True),
        )
        op.execute(
            sa.text("INSERT INTO audit_chain_state (id, tip) VALUES (1, :tip)").bindparams(tip=GENESIS)
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("audit_chain_state"):
        op.drop_table("audit_chain_state")
    if insp.has_table("audit_logs"):
        cols = {c["name"] for c in insp.get_columns("audit_logs")}
        if "entry_hash" in cols:
            op.drop_column("audit_logs", "entry_hash")
