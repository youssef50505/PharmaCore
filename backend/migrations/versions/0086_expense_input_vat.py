"""An expense carries the VAT inside it, so the return claims it (#2075).

A 1,140.00 utility bill with 14% VAT booked 1,140.00 to the expense account and nothing to the VAT payable: the tax
the pharmacy had already paid was a cost of the month, and the return went out with that 140.00 missing from the
input VAT, so the owner paid tax he had already paid at the meter.

The row keeps the tax it was entered with, and the ledger books the net to the expense account and the tax as a debit
to 2100 - the same account a received order's input VAT debits. Existing rows take 0.00, which is what they were
booked as: no backfill, no guess at a rate nobody wrote down.

A CHECK constraint on the pair was dropped on purpose: revision 0030 builds its SQLite triggers from the live
`VALUE_CHECKS` dict, so an entry added here would be replayed against the expenses table as it stood in 0030 - before
this column existed - and every upgrade would fail. The service refuses `tax_amount > amount` with a 400 instead.

The revision id is numbered at merge, one above main's head (0085_line_tax_treatment), so it never chains onto
another open pull request: whichever migration lands next takes the next free number and this one moves with it.

Rollback: `alembic downgrade 0085_line_tax_treatment` refuses while any expense carries a tax, naming the rows that
stopped it. Dropping the column would leave the input VAT the ledger already claimed unbacked - the record the VAT
return is defended with - so the downgrade fails loudly instead of losing it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0086_expense_input_vat"
down_revision = "0085_line_tax_treatment"
branch_labels = None


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    """Add the column only when the table does not already carry it.

    The baseline revision builds the tables from the application's own models, so a database upgraded from scratch
    already has every column the models declare; only an install that predates this revision needs the ALTER.
    """
    bind = op.get_bind()
    if "expenses" not in set(sa.inspect(bind).get_table_names()):
        return
    if "tax_amount" in _columns(bind, "expenses"):
        return
    op.add_column("expenses", sa.Column("tax_amount", sa.Numeric(14, 2, asdecimal=False), nullable=False,
                                        server_default="0"))


def downgrade() -> None:
    bind = op.get_bind()
    if "expenses" not in set(sa.inspect(bind).get_table_names()) or "tax_amount" not in _columns(bind, "expenses"):
        return
    rows = bind.execute(sa.text("SELECT id, amount, tax_amount FROM expenses WHERE tax_amount > 0 LIMIT 20")).fetchall()
    if rows:
        listed = ", ".join(f"#{r[0]} ({r[2]} of {r[1]})" for r in rows)
        raise RuntimeError(f"{len(rows)} expense rows carry a VAT that the ledger already claimed as input VAT "
                           f"({listed}). Reversing them is the owner's call: nothing was dropped.")
    op.drop_column("expenses", "tax_amount")
