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
    # A database the application has already built from the models has this column, and a database that predates the
    # column does not: the drill and the test suite run this migration over both. Adding it blindly fails the second
    # case with "duplicate column name: source" and takes every shard down with it.
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("medicine_price_history")}
    if "source" not in columns:
        op.add_column("medicine_price_history", sa.Column("source", sa.String(length=20), nullable=True))


def downgrade() -> None:
    op.drop_column("medicine_price_history", "source")
