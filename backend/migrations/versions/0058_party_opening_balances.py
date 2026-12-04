"""Opening balance per supplier and per customer (what we owed and what we were owed on day one).

Revision ID: 0058_party_opening_balances
Revises: 0057_fold_search_indexes
Create Date: 2026-12-04

New table only, no stored data is changed or dropped. One row per supplier or customer (unique kind + party),
so posting the same opening twice cannot double it. Rollback: `alembic downgrade 0057_fold_search_indexes` drops
the table; the supplier and customer balances and opening ledger versions already written stay as they are.
Idempotent: the app also creates the table at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0058_party_opening_balances"
down_revision = "0057_fold_search_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "party_opening_balances" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "party_opening_balances",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("party_id", sa.Integer, nullable=False),
        sa.Column("as_of", sa.Date, nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("note", sa.String(255), nullable=True),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime, nullable=True),
        sa.UniqueConstraint("kind", "party_id", name="uq_party_opening"),
    )
    op.create_index("ix_party_opening_balances_id", "party_opening_balances", ["id"])


def downgrade() -> None:
    op.drop_table("party_opening_balances")
