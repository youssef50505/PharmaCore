"""A return waiting for the owner carries the return's value and the debt it cancels, not only the cash.

Revision ID: 0100_return_request_value
Revises: 0099_barcode_kind
Create Date: 2026-12-11

The owner's return limit was measured on the cash that leaves the drawer, so a credit return that cancelled more
debt than the limit ran with no request at all, and the owner saw only the drawer figure of the ones that did
wait: a 268.00 return with 68.00 out of the drawer cancelled 200.00 of debt under a 200.00 limit (#2041). The
request now records the return's whole value and the part that settles a customer's balance beside the cash, and
the limit reads the value with the cash as a second check.

Existing rows keep NULL for both columns: they were asked for under the old rule, and the panel falls back to the
cash figure rather than inventing a value nobody signed.

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0099_barcode_kind` drops the two columns.
"""
from alembic import op
import sqlalchemy as sa
from app.models.base import Money  # the model's own type: a migration that writes sa.Numeric by hand drifts from it

revision = "0100_return_request_value"
down_revision = "0099_barcode_kind"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("return_approval_requests")}
    if "refund_value" not in cols:
        op.add_column("return_approval_requests", sa.Column("refund_value", Money, nullable=True))
    if "debt_cancelled" not in cols:
        op.add_column("return_approval_requests", sa.Column("debt_cancelled", Money, nullable=True))


def downgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("return_approval_requests")}
    if "debt_cancelled" in cols:
        op.drop_column("return_approval_requests", "debt_cancelled")
    if "refund_value" in cols:
        op.drop_column("return_approval_requests", "refund_value")
