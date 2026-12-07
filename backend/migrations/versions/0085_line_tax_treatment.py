"""A sale line carries its own VAT treatment (#1683).

The revision id carries no sequence number on purpose: this branch hangs off main's head as it stood when the PR was
written (0084_supplier_credit_note_tax) and the workflow lane numbers it at merge, so it never chains onto another
open pull request.

One shop rate applied to the whole discounted subtotal cannot express a pharmacy's basket: an exempt medicine sold
beside a taxable supplement was charged the shop's VAT, and the e-invoice declared it at that rate.

The catalogue gains a treatment, a reason code from a closed set (so an auditor reads one of four categories rather
than free text) and an optional note; the sale line snapshots all of it with the rate and the tax it was charged, so a
past invoice explains itself from its own row after the medicine has been reclassified twice since.

Existing rows default to the shop rate and `shop_default`, which is exactly what they were charged: no price, no
receipt and no filed VAT figure moves. Sale lines sold before this revision keep NULL, read as the shop rate.

Rollback: `alembic downgrade 0084_supplier_credit_note_tax` refuses while any row is classified, naming the rows that
stopped it. Dropping the columns would lose the reason a line was not taxed - the record the VAT return is defended
with - so the downgrade fails loudly instead of losing it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0085_line_tax_treatment"
down_revision = "0084_supplier_credit_note_tax"
branch_labels = None
depends_on = None

TREATMENTS = ("shop", "exempt", "zero")
REASONS = ("shop_default", "vat_exempt_medicine", "zero_rated_export", "owner_manual")

MEDICINE_COLUMNS = (
    sa.Column("tax_treatment", sa.String(8), nullable=False, server_default="shop"),
    sa.Column("tax_reason_code", sa.String(32), nullable=False, server_default="shop_default"),
    sa.Column("tax_note", sa.String(200), nullable=False, server_default=""),
)
SALE_ITEM_COLUMNS = (
    sa.Column("tax_treatment", sa.String(8), nullable=True),
    sa.Column("tax_reason_code", sa.String(32), nullable=True),
    sa.Column("tax_note", sa.String(200), nullable=True),
    sa.Column("tax_rate_pct", sa.Numeric(6, 3), nullable=True),
    sa.Column("tax_amount", sa.Numeric(12, 2), nullable=True),
)


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    for table, columns in (("medicines", MEDICINE_COLUMNS), ("sale_items", SALE_ITEM_COLUMNS)):
        if table not in tables:
            continue
        have = _columns(bind, table)
        for column in columns:
            if column.name not in have:
                op.add_column(table, column)


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "medicines" not in tables or "sale_items" not in tables:
        return
    stopped = []
    if "tax_treatment" in _columns(bind, "medicines"):
        stopped += [dict(r._mapping) for r in bind.execute(sa.text(
            "SELECT id, name_en, tax_treatment, tax_reason_code FROM medicines "
            "WHERE tax_treatment <> 'shop' ORDER BY id LIMIT 20"
        ))]
    if "tax_treatment" in _columns(bind, "sale_items"):
        stopped += [dict(r._mapping) for r in bind.execute(sa.text(
            "SELECT id, medicine_name_en AS name_en, tax_treatment, tax_reason_code FROM sale_items "
            "WHERE tax_treatment IS NOT NULL AND tax_treatment <> 'shop' ORDER BY id LIMIT 20"
        ))]
    if stopped:
        named = ", ".join(f"#{r['id']} {r['name_en']} ({r['tax_treatment']}/{r['tax_reason_code']})" for r in stopped)
        raise RuntimeError(
            "Refusing to drop the VAT treatment columns: "
            f"{len(stopped)} row(s) carry a treatment that is not the shop rate - {named}. "
            "Dropping the columns would lose the reason those lines were not taxed. "
            "Set them back to 'shop' first, or stay on this revision."
        )
    for table, columns in (("sale_items", SALE_ITEM_COLUMNS), ("medicines", MEDICINE_COLUMNS)):
        have = _columns(bind, table)
        for column in columns:
            if column.name in have:
                op.drop_column(table, column.name)
