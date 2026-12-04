"""A return on a split-tender sale records how it went back per rail.

Revision ID: 0058_sale_return_rails
Revises: 0057_fold_search_indexes
Create Date: 2026-12-04

sale_returns.rails: JSON {rail: amount}. Set only for a return on a split-tender sale (main agent decision
15:06 Dec 4, 2026, per-rail refund fix); NULL everywhere else, so every existing row and every single-tender return
reads exactly as before through refund_method. Rollback: `alembic downgrade 0057_fold_search_indexes` drops
the column; returns of split sales made meanwhile fall back to the old single-rail reading.
"""
from alembic import op
import sqlalchemy as sa


revision = "0058_sale_return_rails"
down_revision = "0057_fold_search_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "rails" not in {c["name"] for c in sa.inspect(bind).get_columns("sale_returns")}:
        op.add_column("sale_returns", sa.Column("rails", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "rails" in {c["name"] for c in sa.inspect(bind).get_columns("sale_returns")}:
        with op.batch_alter_table("sale_returns") as batch:
            batch.drop_column("rails")
