"""A cost nobody typed is unknown, not 0.

Revision ID: 0086_unknown_medicine_cost
Revises: 0084_supplier_credit_note_tax
Create Date: 2026-12-07

Numbered at merge, one above main's head (0085_line_tax_treatment), so it never chains onto another open pull request.

The medicine form opened with 50 in the cost box and 70 in the selling box, the order line with a cost of 50, the
supplier payment with 1000 and the expense with 500. A prefilled money figure becomes real money somebody pays: a
medicine saved in a hurry carried a cost nobody decided. Refusing the empty box instead is not the whole answer
either, because the cost of a new medicine is only known when the batch arrives, and 0 is worse than "unknown": it
reads as "arrived free" and prints a 100% margin on a cost nobody knows (#1868).

So the medicine's own cost column can hold "unknown". Nothing else changes: no row is rewritten, no figure is
recalculated, and every price already stored stays exactly what it was.

Idempotent: a column that is already nullable is left alone.
Rollback: NULLs become 0 before the column goes back to NOT NULL, because a NULL cannot live in a NOT NULL column and
dropping the rows would be worse.
"""
from alembic import op
import sqlalchemy as sa

revision = "0086_unknown_medicine_cost"
down_revision = "0085_line_tax_treatment"
branch_labels = None
depends_on = None

# One column only: a purchase order line's unit cost is the liability itself (po_received_value builds what the
# pharmacy owes the supplier on it), and a payable of an unknown amount is a hole in the books, not a figure (#1868).
COST_COLUMNS = (("medicines", "purchase_price"),)


def _column(bind, table: str, name: str):
    if table not in set(sa.inspect(bind).get_table_names()):
        return None
    for c in sa.inspect(bind).get_columns(table):
        if c["name"] == name:
            return c
    return None


def upgrade() -> None:
    bind = op.get_bind()
    for table, name in COST_COLUMNS:
        col = _column(bind, table, name)
        if col is None or col["nullable"]:
            continue
        with op.batch_alter_table(table) as batch:
            batch.alter_column(name, existing_type=col["type"], nullable=True)


def downgrade() -> None:
    bind = op.get_bind()
    for table, name in COST_COLUMNS:
        col = _column(bind, table, name)
        if col is None or not col["nullable"]:
            continue
        op.execute(f"UPDATE {table} SET {name} = 0 WHERE {name} IS NULL")  # noqa: S608 - fixed table and column names
        with op.batch_alter_table(table) as batch:
            batch.alter_column(name, existing_type=col["type"], nullable=False)
