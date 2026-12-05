"""A supplier credit note says what its quantity counts: boxes or tablets.

Returning a lot used to be whole boxes only, so `supplier_credit_notes.quantity` was always boxes and the column did
not say so. A lot whose boxes are all opened still holds tablets that belong to the supplier, and returning them
writes a note whose quantity counts tablets - the same column, a different unit, and nothing to tell them apart.

This adds `unit`, defaulting to 'box' so every existing note keeps its meaning. The note's amount was always money and
is unaffected.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0076_payroll_books_columns` drops the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0074_credit_note_unit"
down_revision = "0076_payroll_books_columns"  # main's real head when this lands, not 0072
branch_labels = None
depends_on = None


def _have(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns("supplier_credit_notes")}


def upgrade() -> None:
    if "unit" not in _have(op.get_bind()):
        op.add_column("supplier_credit_notes",
                      sa.Column("unit", sa.String(10), nullable=False, server_default="box"))


def downgrade() -> None:
    if "unit" in _have(op.get_bind()):
        op.drop_column("supplier_credit_notes", "unit")
