"""Held invoices: a cart parked at the till.

Revision ID: 0063_held_invoices
Revises: 0062_audit_chain_mac
Create Date: 2026-12-05

The POS can hold a cart while the customer steps away (to fetch cash, to ask the doctor) and serve the next person
in the meantime. A hold is a saved cart and nothing else: no stock is reserved, no drawer money moves and no ledger
row is written. It belongs to the branch and the drawer that parked it, carries the cart as the till sent it, and
expires so yesterday's carts never crowd the till. New table only; nothing existing is read or rewritten.
Rollback: `alembic downgrade 0062_audit_chain_mac` drops the table.
"""
from alembic import op
import sqlalchemy as sa

revision = "0063_held_invoices"
down_revision = "0062_audit_chain_mac"
branch_labels = None
depends_on = None


def _tables(bind) -> set:
    return set(sa.inspect(bind).get_table_names())


def upgrade() -> None:
    bind = op.get_bind()
    if "held_invoices" in _tables(bind):
        return
    op.create_table(
        "held_invoices",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=False),
        sa.Column("shift_id", sa.Integer, nullable=True),  # the drawer that parked it (no FK: see 0039)
        sa.Column("register_id", sa.Integer, nullable=True),
        sa.Column("customer_id", sa.Integer, nullable=True),
        sa.Column("customer_name", sa.String(140), nullable=True),
        sa.Column("note", sa.String(255), nullable=True),
        sa.Column("payload", sa.Text, nullable=False),
        sa.Column("item_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("estimated_total", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("status", sa.String(12), nullable=False, server_default="held"),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=True),
        sa.Column("expires_at", sa.DateTime, nullable=True),
        sa.Column("resumed_at", sa.DateTime, nullable=True),
        sa.Column("resumed_by", sa.Integer, nullable=True),
        sa.Column("discarded_at", sa.DateTime, nullable=True),
        sa.Column("discarded_by", sa.Integer, nullable=True),
        sa.Column("discard_reason", sa.String(255), nullable=True),
    )
    for name, cols in (
        ("ix_held_invoices_id", ["id"]),
        ("ix_held_invoices_branch_id", ["branch_id"]),
        ("ix_held_invoices_shift_id", ["shift_id"]),
        ("ix_held_invoices_customer_id", ["customer_id"]),
        ("ix_held_invoices_status", ["status"]),
        ("ix_held_invoices_created_at", ["created_at"]),
        ("ix_held_invoices_expires_at", ["expires_at"]),
        ("ix_held_invoices_branch_status", ["branch_id", "status"]),
    ):
        op.create_index(name, "held_invoices", cols)


def downgrade() -> None:
    bind = op.get_bind()
    if "held_invoices" in _tables(bind):
        op.drop_table("held_invoices")
