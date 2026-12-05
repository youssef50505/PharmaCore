"""A payment to the insurance and tax authority closes the payables the payroll run credited.

Revision ID: 0078_statutory_settlements
Revises: 0077_employer_insurance
Create Date: 2026-12-05

The payroll run credits 2200 (employee insurance withheld), 2210 (income tax withheld) and 2220 (the employer's own
insurance share). Nothing in the app debited them, so remitting to the authority could only be recorded as an Expense,
which charged the same cost a second time in the profit and loss and left the liabilities on the balance sheet forever
(issue 1333). This table records the money that actually leaves: the total remitted, the part of it that closed each of
the three accounts, the drawer or bank it left from, and the day the money moved.

No existing row is touched: the table starts empty, so every recorded and every closed month keeps the figure it had.

Idempotent: a table that already exists is left alone.
Rollback: `alembic downgrade 0077_employer_insurance` drops the table; the payables it settled show as owed again.
"""
from alembic import op
import sqlalchemy as sa

revision = "0078_statutory_settlements"
down_revision = "0077_employer_insurance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "statutory_settlements" in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        "statutory_settlements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id"), nullable=True),
        sa.Column("shift_id", sa.Integer(), nullable=True),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("insurance_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("tax_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("employer_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("payment_method", sa.String(40), server_default="cash"),
        sa.Column("reference_no", sa.String(80), server_default=""),
        sa.Column("notes", sa.String(255), server_default=""),
        sa.Column("paid_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("paid_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("amount > 0", name="ck_statutory_settlements_amount_positive"),
        sa.CheckConstraint("insurance_amount >= 0 AND tax_amount >= 0 AND employer_amount >= 0",
                           name="ck_statutory_settlements_parts_non_negative"),
    )
    op.create_index("ix_statutory_settlements_id", "statutory_settlements", ["id"])
    op.create_index("ix_statutory_settlements_branch_id", "statutory_settlements", ["branch_id"])
    op.create_index("ix_statutory_settlements_shift_id", "statutory_settlements", ["shift_id"])
    op.create_index("ix_statutory_settlements_paid_at", "statutory_settlements", ["paid_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "statutory_settlements" in set(sa.inspect(bind).get_table_names()):
        op.drop_table("statutory_settlements")
