"""A person confirmed the packaging, so 1 x 1 stops being a question (#1868).

`strips_per_box = 1` and `tablets_per_strip = 1` are what a catalogue file with no packaging columns leaves behind, and
they are also the truth for a medicine sold by the unit. The two cannot be told apart from the numbers, so the screen
asked forever: the "packaging not confirmed" list could only ever grow. This column records the moment a human said
the numbers are right; NULL means nobody looked.

Nothing else changes: the numbers stay as they are, stock and prices are untouched, and a row that already exists keeps
NULL, which means "not confirmed yet" - the honest reading of data nobody checked.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0085_line_tax_treatment` drops the column and leaves the medicines as they are.
"""
from alembic import op
import sqlalchemy as sa

revision = "0091_packaging_confirmed"
down_revision = "0085_line_tax_treatment"
branch_labels = None
depends_on = None

TABLE = "medicines"
COLUMN = "packaging_confirmed_at"


def _columns(bind) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(TABLE)}


def upgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names()):
        return
    if COLUMN not in _columns(bind):
        op.add_column(TABLE, sa.Column(COLUMN, sa.DateTime(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if TABLE not in set(sa.inspect(bind).get_table_names()):
        return
    if COLUMN in _columns(bind):
        # plain DROP COLUMN: a batch rebuild of medicines reflects the whole schema and trips over the unrelated
        # tables other revisions rebuilt (same choice as 0064 and 0083)
        op.drop_column(TABLE, COLUMN)
