"""A return waiting for the owner remembers the drawer it was asked at (#2013).

`return_approval_requests` recorded the branch, the invoice and the person, and not the shift. So a shift could close
"balanced" while a pending return worth 268.00 was still holding the customer's money - measured on the QC scenario,
`difference 0` with the 268.00 in the drawer - and the shift that paid it afterwards carried the refund as if it had
sold and refunded the goods itself, because nothing on the request said which drawer asked.

The column is what lets both slips tell the truth: the closing shift prints the requests still waiting on it, and the
shift that pays one prints the shift it came from. It is nullable with no default, and the rows written before this
revision keep NULL - an older request has no drawer to name, and the paying shift says "an earlier shift" rather than
guessing one.

Rollback: dropping the column loses only that provenance. It does not move money or change any return.
"""
from alembic import op
import sqlalchemy as sa

revision = "0095_return_request_shift"
down_revision = "0094_customer_payment_alloc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("return_approval_requests")}
    if "shift_id" in columns:
        return
    op.add_column("return_approval_requests", sa.Column("shift_id", sa.Integer(), nullable=True))
    op.create_index("ix_return_approval_requests_shift_id", "return_approval_requests", ["shift_id"])


def downgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("return_approval_requests")}
    if "shift_id" not in columns:
        return
    op.drop_index("ix_return_approval_requests_shift_id", table_name="return_approval_requests")
    op.drop_column("return_approval_requests", "shift_id")
