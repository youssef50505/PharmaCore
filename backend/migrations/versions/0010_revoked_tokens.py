"""Add revoked_tokens (logout denylist).

Revision ID: 0010_revoked_tokens
Revises: 0009_pg_trgm_search_indexes
Create Date: 2026-11-27

New table only, no stored data is changed. Rollback: `alembic downgrade 0009_pg_trgm_search_indexes`
drops the table (tokens logged out earlier would work again until they expire). The app also
creates the table at startup (create_all).
"""
from alembic import op
import sqlalchemy as sa

revision = "0010_revoked_tokens"
down_revision = "0009_pg_trgm_search_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "revoked_tokens" in sa.inspect(bind).get_table_names():
        return  # create_all already made it
    op.create_table(
        "revoked_tokens",
        sa.Column("jti", sa.String(64), primary_key=True),
        sa.Column("expires_at", sa.Float, nullable=False),
    )
    op.create_index("ix_revoked_tokens_expires_at", "revoked_tokens", ["expires_at"])


def downgrade() -> None:
    op.drop_table("revoked_tokens")
