"""the price history says where the move came from

Revision ID: 0088_price_history_source
Revises: 0087_sale_return_tax_amount
"""
import sqlalchemy as sa
from alembic import op

revision = "0088_price_history_source"
down_revision = "0087_sale_return_tax_amount"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("medicine_price_history", sa.Column("source", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("medicine_price_history", "source")
