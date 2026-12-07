"""Sale lines record their own VAT treatment.

VAT in Egypt is charged per item, and the e-invoice declares it line by line. The sale kept one rate for the whole
invoice and had nowhere to say that a line is exempt, so an exempt medicine sold next to a taxed one was charged the
invoice rate on the paper and in the books, and the e-invoice declared a taxable amount for a supply that carries
none (#1683).

`tax_exempt` marks the line, `tax_amount` stores the VAT the line actually carried, in whole piastres, so the receipt,
the e-invoice and a return all read the same figure instead of re-deriving it. Existing rows keep 0 / false, which
means "not recorded": their tax is still the invoice's tax pro-rated as before. Nothing is deleted or recalculated.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0084_supplier_credit_note_tax` drops both columns and leaves the data as it is.
"""
from alembic import op
import sqlalchemy as sa

revision = "0085_sale_item_tax_treatment"
down_revision = "0084_supplier_credit_note_tax"
branch_labels = None
depends_on = None

COLUMNS = ("tax_exempt", "tax_amount")


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("sale_items")}


def upgrade() -> None:
    bind = op.get_bind()
    if "sale_items" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    if "tax_exempt" not in have:
        op.add_column("sale_items", sa.Column("tax_exempt", sa.Boolean(), nullable=False, server_default="0"))
    if "tax_amount" not in have:
        op.add_column("sale_items", sa.Column("tax_amount", sa.Numeric(12, 2), nullable=False, server_default="0"))


def downgrade() -> None:
    bind = op.get_bind()
    if "sale_items" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind)
    for name in COLUMNS:
        if name in have:
            op.drop_column("sale_items", name)
