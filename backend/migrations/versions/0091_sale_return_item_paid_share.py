"""sale_return_items.paid_share: what the customer paid for the line a return gives back (#1939 follow-up)

A posted refund is a money document. The customer holds a paper that says how much of it was VAT, and the day book,
the VAT book and the monthly report have to print that figure for ever. Until now the VAT was re-derived on every
read as `line.tax_amount x returned.amount / paid_by_line(sale)[line.id]`, and `paid_by_line` is a rule of the day:
changing the split rule rewrote days that were already closed. On a 192.60 bill (100.00 taxable + 100.00 exempt, a
20.00 discount, 14%) the same posted return read 12.60 of VAT under one split and 12.67 under the one before it,
moving 0.07 between 2100 and 4900 while the printed voucher still said 12.60.

The column is nullable with no default, so every row written before it reads NULL - "not stored", not "zero" - and
the reader keeps the old formula for those rows only. Nothing is backfilled: the share a past return carried was
never recorded, and inventing one is exactly what this column exists to stop.
"""
from alembic import op
import sqlalchemy as sa

revision = "0091_sale_return_item_paid_share"
down_revision = "0087_sale_return_tax_amount"  # re-point to the head at merge time (0088-0090 are reserved for #2233 / #2240 / #2154)
branch_labels = None
depends_on = None


def _has_paid_share() -> bool:
    # 0001_baseline creates every table from the current models, so on a fresh database this column already exists
    # before this revision runs. Adding it again raises "duplicate column" on SQLite and Postgres alike. Same guard
    # as 0087_sale_return_tax_amount.
    return "paid_share" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("sale_return_items")}


def upgrade():
    if _has_paid_share():
        return
    op.add_column("sale_return_items", sa.Column("paid_share", sa.Numeric(14, 2), nullable=True))


def downgrade():
    if not _has_paid_share():
        return
    op.drop_column("sale_return_items", "paid_share")
