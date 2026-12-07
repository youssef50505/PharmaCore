"""sale_returns.tax_amount and price_difference: what a return invoice hands back (#2074, #2159)

A stand-alone return invoice has no sale to read a line tax from, so the ledger had nothing to book and the VAT on
returned goods stayed in the shop's books. The column stores the figure the return itself hands back, nullable with a
zero default, so every existing row keeps today's answer (no backfill, nothing guessed).
"""
from alembic import op
import sqlalchemy as sa

revision = "0087_sale_return_tax_amount"
down_revision = "0085_line_tax_treatment"  # re-point to the head at merge time (0086 is reserved for #2075)
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("sale_returns", sa.Column("tax_amount", sa.Numeric(12, 2), nullable=True, server_default="0"))
    # what the customer paid for the goods coming back, less the money handed over: a damaged box returned for less
    # states the difference instead of losing it. Zero on every existing row - nothing is guessed for the past (#2159)
    op.add_column("sale_returns", sa.Column("price_difference", sa.Numeric(12, 2), nullable=True, server_default="0"))


def downgrade():
    op.drop_column("sale_returns", "price_difference")
    op.drop_column("sale_returns", "tax_amount")
