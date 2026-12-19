"""A credit note for goods returned to a supplier carries the VAT share of what came back.

Revision ID: 0084_supplier_credit_note_tax
Revises: 0083_sale_item_sold_unit
Create Date: 2026-12-07

Receiving an order books its VAT as a 2100 debit and adds the same tax to what the supplier is owed. Returning part of
that order did neither: the credit note was priced on the goods alone, so the payable kept the tax and the VAT report
still counted it as input VAT paid on goods the pharmacy had given back.

Existing notes keep 0, which is what they were worth on this column: nothing is recalculated and no past month's
report changes.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0083_sale_item_sold_unit` drops the column and leaves the data as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0084_supplier_credit_note_tax"
down_revision = "0083_sale_item_sold_unit"
branch_labels = None
depends_on = None


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("supplier_credit_notes")}


def upgrade() -> None:
    bind = op.get_bind()
    if "supplier_credit_notes" not in set(sa.inspect(bind).get_table_names()):
        return
    if "tax_amount" not in _columns(bind):
        op.add_column("supplier_credit_notes",
                      sa.Column("tax_amount", sa.Numeric(14, 2, asdecimal=False), nullable=True, server_default="0"))


def downgrade() -> None:
    bind = op.get_bind()
    if "supplier_credit_notes" not in set(sa.inspect(bind).get_table_names()):
        return
    if "tax_amount" in _columns(bind):
        op.drop_column("supplier_credit_notes", "tax_amount")
