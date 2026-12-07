"""sale_returns.tax_amount: the VAT a return invoice hands back (#2074)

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


def _has_tax_amount() -> bool:
    # 0001_baseline creates every table from the current models (Base.metadata.create_all), so on a fresh database
    # this column already exists before this revision runs. Adding it again raises "duplicate column" on SQLite and
    # Postgres alike, and the upgrade stops with nothing to show for it. Same guard as 0055_po_tax_amount (#2135).
    return "tax_amount" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("sale_returns")}


def upgrade():
    if _has_tax_amount():
        return
    op.add_column("sale_returns", sa.Column("tax_amount", sa.Numeric(12, 2), nullable=True, server_default="0"))


def downgrade():
    if not _has_tax_amount():
        return
    op.drop_column("sale_returns", "tax_amount")
