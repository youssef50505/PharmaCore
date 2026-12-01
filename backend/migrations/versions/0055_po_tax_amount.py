"""Optional input VAT per purchase order (issue 242).

Revision ID: 0055_po_tax_amount
Revises: 0053_supplier_name_pair_unique
Create Date: 2026-12-02

purchase_orders.tax_amount: the VAT on the supplier invoice, entered by the owner (many medicines are
zero-rated or exempt, so it stays NULL/0 for most orders). NULL changes nothing: the ledger books goods
received exactly like before, and the VAT report stays output-only with `input_vat_recorded` false.
When set, the supplier is owed the received value PLUS the tax (unit costs are net of it): the first
receipt adds it to the supplier balance and the ledger books it as a 2100 debit on the first receipt day,
and the VAT report nets it as `net_vat_payable` while keeping `net_tax_due` output-only. Rollback: `alembic downgrade 0053_supplier_name_pair_unique` drops the column;
the ledger and report then ignore input VAT again.
"""
from alembic import op
import sqlalchemy as sa


revision = "0055_po_tax_amount"
down_revision = "0053_supplier_name_pair_unique"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "tax_amount" not in {c["name"] for c in sa.inspect(bind).get_columns("purchase_orders")}:
        op.add_column("purchase_orders", sa.Column("tax_amount", sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "tax_amount" in {c["name"] for c in sa.inspect(bind).get_columns("purchase_orders")}:
        with op.batch_alter_table("purchase_orders") as batch:
            batch.drop_column("tax_amount")
