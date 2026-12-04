"""Seal the audit chain state: sealed_count + mac columns, backfilled for existing installs.

Revision ID: 0062_audit_chain_mac
Revises: 0061_claim_settlement_drawer
Create Date: 2026-12-04

D72: the chain tip alone is forgeable without the server secret (its value is stored on the
last audit row), so an attacker with SQL access could delete the newest audit rows and rewind
audit_chain_state.tip to the new tail's own hash undetected. The state row now also holds the
number of sealed rows the tip covers and an HMAC over (tip, sealed_count). Idempotent.
"""
from alembic import op
import sqlalchemy as sa

revision = "0062_audit_chain_mac"
down_revision = "0061_claim_settlement_drawer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("audit_chain_state"):
        return
    cols = {c["name"] for c in insp.get_columns("audit_chain_state")}
    if "sealed_count" not in cols:
        op.add_column("audit_chain_state", sa.Column("sealed_count", sa.Integer(), nullable=True))
    if "mac" not in cols:
        op.add_column("audit_chain_state", sa.Column("mac", sa.String(64), nullable=True))

    # Backfill the existing state row: count the sealed audit rows and seal (tip, count).
    # Rows without entry_hash are pre-0020 legacy rows; the chain starts at the first sealed row.
    if insp.has_table("audit_logs"):
        from app.core.audit_integrity import GENESIS, compute_state_mac

        row = bind.execute(sa.text("SELECT tip, mac FROM audit_chain_state WHERE id = 1")).first()
        if row is not None and row.mac is None:
            count = bind.execute(
                sa.text("SELECT COUNT(*) FROM audit_logs WHERE entry_hash IS NOT NULL")
            ).scalar_one()
            tip = row.tip if count else GENESIS
            bind.execute(
                sa.text("UPDATE audit_chain_state SET sealed_count = :n, mac = :m WHERE id = 1"),
                {"n": count, "m": compute_state_mac(tip, count)},
            )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if insp.has_table("audit_chain_state"):
        cols = {c["name"] for c in insp.get_columns("audit_chain_state")}
        if "mac" in cols:
            op.drop_column("audit_chain_state", "mac")
        if "sealed_count" in cols:
            op.drop_column("audit_chain_state", "sealed_count")
