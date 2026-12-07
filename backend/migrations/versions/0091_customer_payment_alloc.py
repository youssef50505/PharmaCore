"""A customer payment records which invoice it settled (#2006).

`record_payment` lowered `debt_balance` and stored the branch that took the money, and nothing recorded which invoice
the money paid. The ledger credits a branch's receivable by filtering payments on that branch, so a payment taken in
branch 2 against branch 1's invoice credited branch 2's receivable and left branch 1 carrying a debt that had been
paid: measured on the QC scenario (570.00 of debt, 100.00 paid in branch 2 against a branch 1 invoice) the branches
read 228.00 + 242.00 where the truth is 128.00 + 342.00. The shop's totals were right, so nothing ever flagged it.

This table is the missing link: one row per invoice a payment paid, oldest first, the same order the customer
statement shows. The ledger books the payment from these rows, so cash lands in the branch that collected it and the
receivable comes off the branch that owns the invoice, with account 1150 carrying the difference between them.

Existing payments keep no allocation and keep booking exactly as they did: nothing is migrated, and the first
allocation written is the first payment taken after this revision.

Rollback: `alembic downgrade 0087_sale_return_tax_amount` refuses while any allocation exists, naming the payments that
carry one. Dropping the table would put the branches back to guessing which invoice the money settled - the defect this
revision exists to end - so the downgrade fails loudly instead of losing it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0091_customer_payment_alloc"
down_revision = "0087_sale_return_tax_amount"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "customer_payment_allocations" in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        "customer_payment_allocations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("payment_id", sa.Integer(), sa.ForeignKey("customer_payments.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sale_id", sa.Integer(), sa.ForeignKey("sales.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    # the model declares `id` with index=True, the same as every other table here (0037 and its neighbours), so the
    # migration has to create it or autogenerate reports drift the first time it runs (#2042)
    op.create_index("ix_customer_payment_allocations_id", "customer_payment_allocations", ["id"])
    op.create_index("ix_customer_payment_allocations_payment_id", "customer_payment_allocations", ["payment_id"])
    op.create_index("ix_customer_payment_allocations_sale_id", "customer_payment_allocations", ["sale_id"])
    op.create_index("ix_customer_payment_allocations_created_at", "customer_payment_allocations", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "customer_payment_allocations" not in set(sa.inspect(bind).get_table_names()):
        return
    rows = [dict(r._mapping) for r in bind.execute(sa.text(
        "SELECT payment_id, sale_id, amount FROM customer_payment_allocations ORDER BY id LIMIT 20"))]
    if rows:
        named = ", ".join(f"payment #{r['payment_id']} -> invoice #{r['sale_id']} ({r['amount']})" for r in rows)
        raise RuntimeError(
            "Refusing to drop the payment allocations: "
            f"{len(rows)} row(s) record which invoice a payment settled - {named}. "
            "Dropping the table would put the branches back to guessing which invoice the money paid. "
            "Stay on this revision."
        )
    op.drop_table("customer_payment_allocations")
