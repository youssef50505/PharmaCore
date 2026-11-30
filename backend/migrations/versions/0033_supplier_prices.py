"""Supplier price lists: the supplier_prices table.

Revision ID: 0033_supplier_prices
Revises: 0032_transfer_in_transit
Create Date: 2026-11-30

One new table (unique per supplier and medicine). No existing data is changed. Rollback:
`alembic downgrade 0032_transfer_in_transit` drops it (the quoted prices are lost, export them first).
Idempotent: skips the table if it exists.
"""
from alembic import op
import sqlalchemy as sa

revision = "0033_supplier_prices"
down_revision = "0032_transfer_in_transit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "supplier_prices" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "supplier_prices",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("supplier_id", sa.Integer, sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("medicine_id", sa.Integer, sa.ForeignKey("medicines.id"), nullable=False),
        sa.Column("unit_price", sa.Numeric(14, 4), nullable=False),
        sa.Column("lead_days", sa.Integer, nullable=False, server_default="0"),
        sa.Column("min_order_qty", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_by", sa.Integer, nullable=True),
        sa.Column("updated_at", sa.DateTime, nullable=True),
    )
    op.create_index("ix_supplier_prices_id", "supplier_prices", ["id"])
    op.create_index("ix_supplier_prices_medicine_id", "supplier_prices", ["medicine_id"])
    op.create_index("uq_supplier_prices_supplier_medicine", "supplier_prices", ["supplier_id", "medicine_id"], unique=True)


def downgrade() -> None:
    if "supplier_prices" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("supplier_prices")
