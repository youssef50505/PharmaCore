"""A reopened drawer starts from the cash the person reopening says is in it (#2028).

A shift that closed on 200.00, had its cash taken out and was reopened expected 400.00 at the next close with 200.00
in the drawer: the drawer segment still started at the shift's first open, so the sale that was already counted,
taken out and closed on was counted a second time.

`reopen_counted_cash` is the count the person standing at the drawer states at the moment of reopening, and the
drawer segment starts there. It is nullable with no default on purpose: null means nobody stated a count, the segment
then starts at zero and the shift says the baseline was not counted, because a zero nobody measured must not read on
the page like a zero somebody counted.

Idempotent: an existing column is left alone.
Rollback: `alembic downgrade 0090_return_customer` drops the column.
"""
from alembic import op
import sqlalchemy as sa

# chains onto main's head as it stands, never onto another pull request: the workflow lane renumbers at merge time
revision = "0091_shift_reopen_counted_cash"
down_revision = "0090_return_customer"
branch_labels = None
depends_on = None

_TABLE = "shifts"
_COLUMN = "reopen_counted_cash"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _COLUMN not in {c["name"] for c in inspector.get_columns(_TABLE)}:
        with op.batch_alter_table(_TABLE) as batch:
            batch.add_column(sa.Column(_COLUMN, sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if _COLUMN in {c["name"] for c in sa.inspect(bind).get_columns(_TABLE)}:
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COLUMN)
