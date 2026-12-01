"""Store the debt/cash split of refunds and returns on debt-bearing sales (credit, short door collections).

Revision ID: 0052_credit_paid_return_split
Revises: 0051_supplier_lookup_indexes
Create Date: 2026-12-01

Decision record: the owner delegated decisions to the main agent (WhatsApp
wamid.HBgMMjAxMTIwODY0Njg0FQIAEhggQUMxOEY2MzE3QzlEMUU0Q0ZGM0I1OTVDQzMwNkVCNDEA, 19:41 Dec 1); main agent decision
19:49 Dec 1: when the customer already paid part or all of the debt and then returns or refunds, the paid part is
handed back as cash and only the still-unpaid remainder cancels debt. The split is stored at write time so past
drawer figures never change when later payments arrive. NULL on older rows: they keep the rule they were written
with (debt first, down payment only as cash), so historical shifts and closings report exactly what they reported
then.

sale_returns.debt_part: of refund_amount, the part that cancelled debt (NULL on older rows).
sales.refund_debt_cancelled: debt a whole-invoice refund cancelled (NULL on older rows).
"""
from alembic import op
import sqlalchemy as sa


revision = "0052_credit_paid_return_split"
down_revision = "0051_supplier_lookup_indexes"
branch_labels = None
depends_on = None

M = sa.Numeric(14, 2)


def upgrade() -> None:
    bind = op.get_bind()
    if "debt_part" not in {c["name"] for c in sa.inspect(bind).get_columns("sale_returns")}:
        op.add_column("sale_returns", sa.Column("debt_part", M, nullable=True))
    if "refund_debt_cancelled" not in {c["name"] for c in sa.inspect(bind).get_columns("sales")}:
        op.add_column("sales", sa.Column("refund_debt_cancelled", M, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if "debt_part" in {c["name"] for c in sa.inspect(bind).get_columns("sale_returns")}:
        with op.batch_alter_table("sale_returns") as batch:
            batch.drop_column("debt_part")
    if "refund_debt_cancelled" in {c["name"] for c in sa.inspect(bind).get_columns("sales")}:
        with op.batch_alter_table("sales") as batch:
            batch.drop_column("refund_debt_cancelled")
