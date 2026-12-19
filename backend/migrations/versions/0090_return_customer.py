"""A return without an invoice can name the customer it came from (#1711).

The invoice-less route had no customer at any layer, so a credit customer was paid cash for goods they had not paid
for and kept the debt. The return now carries `customer_id`, and the pending owner approval carries it too, so the
approval executes the same settlement the pharmacist asked for.

Both columns are nullable: every existing row was a walk-in return, and a walk-in return stays exactly what it was.

Idempotent: an existing column or index is left alone.
Rollback: `alembic downgrade 0089_sale_return_item_paid_share` drops the index and both columns.
"""
from alembic import op
import sqlalchemy as sa

# chains onto main's head as it stands, never onto another pull request: the workflow lane renumbers at merge time
revision = "0090_return_customer"
down_revision = "0089_sale_return_item_paid_share"
branch_labels = None
depends_on = None

_COLUMNS = (
    ("sale_returns", "customer_id", "ix_sale_returns_customer_id"),
    ("return_approval_requests", "customer_id", "ix_return_approval_requests_customer_id"),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table, column, index in _COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            with op.batch_alter_table(table) as batch:
                batch.add_column(sa.Column(column, sa.Integer(),
                                           sa.ForeignKey("customers.id", name=f"fk_{table}_{column}"), nullable=True))
        if index not in {i["name"] for i in sa.inspect(bind).get_indexes(table)}:
            op.create_index(index, table, [column])


def downgrade() -> None:
    bind = op.get_bind()
    for table, column, index in _COLUMNS:
        if index in {i["name"] for i in sa.inspect(bind).get_indexes(table)}:
            op.drop_index(index, table_name=table)
        if column in {c["name"] for c in sa.inspect(bind).get_columns(table)}:
            with op.batch_alter_table(table) as batch:
                batch.drop_column(column)
