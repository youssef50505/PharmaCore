"""A settlement can be reversed, so the row has to remember that it was.

A company pays a claim with a cheque and the cheque bounces. Until now nothing could undo it: the settlement row was
the only record and there was no state on it, so the bank kept money that never arrived and the receivable stayed short
by the same figure, with no call an owner could make to put either back (#1981).

Three columns, all NULL/empty on every existing row: `reversed_at` (the day it was undone), `reversed_by` (who did it)
and `reversal_reason` (why - a reversal with no reason is refused in the service). A NULL `reversed_at` is the
overwhelmingly common case: a settlement that still stands.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0100_return_request_value` drops the three columns.
"""
from alembic import op
import sqlalchemy as sa

revision = "0101_settlement_reversal"
down_revision = "0100_return_request_value"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("claim_settlements")}
    if "reversed_at" not in cols:
        op.add_column("claim_settlements", sa.Column("reversed_at", sa.DateTime(), nullable=True))
    if "reversed_by" not in cols:
        op.add_column("claim_settlements", sa.Column("reversed_by", sa.Integer(), nullable=True))
    if "reversal_reason" not in cols:
        op.add_column("claim_settlements", sa.Column("reversal_reason", sa.String(length=255), nullable=True))
    # the model declares `reversed_at` with index=True: without this the database drifts from the model, and the
    # downgrade below would be dropping an index the upgrade never made
    if "ix_claim_settlements_reversed_at" not in {i["name"] for i in sa.inspect(bind).get_indexes("claim_settlements")}:
        op.create_index("ix_claim_settlements_reversed_at", "claim_settlements", ["reversed_at"])


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    # the index goes before its column: SQLite refuses to drop a column an index still names
    if "ix_claim_settlements_reversed_at" in {i["name"] for i in insp.get_indexes("claim_settlements")}:
        op.drop_index("ix_claim_settlements_reversed_at", table_name="claim_settlements")
    cols = {c["name"] for c in sa.inspect(bind).get_columns("claim_settlements")}
    for name in ("reversal_reason", "reversed_by", "reversed_at"):
        if name in cols:
            op.drop_column("claim_settlements", name)
