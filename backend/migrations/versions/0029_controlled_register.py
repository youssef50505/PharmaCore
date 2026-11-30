"""Controlled-drug register: medicines.controlled_class and the controlled_dispensing table.

Revision ID: 0029_controlled_register
Revises: 0028_sale_payments, 0028_sqlite_value_triggers (merges the two heads)
Create Date: 2026-11-30

Adds one column (default empty = not controlled, so every existing medicine stays as it is) and one new table.
No stored data is changed or dropped. Rollback: `alembic downgrade 0028_sale_payments` removes the column
and the table (prescription details recorded in between are lost, so export them first).
Idempotent: skips what already exists.
"""
from alembic import op
import sqlalchemy as sa

revision = "0029_controlled_register"
down_revision = ("0028_sale_payments", "0028_sqlite_value_triggers")
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "controlled_class" not in {c["name"] for c in insp.get_columns("medicines")}:
        op.add_column("medicines", sa.Column("controlled_class", sa.String(20), nullable=False, server_default=""))
    if "controlled_dispensing" not in insp.get_table_names():
        op.create_table(
            "controlled_dispensing",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("sale_id", sa.Integer, sa.ForeignKey("sales.id"), nullable=False),
            sa.Column("medicine_id", sa.Integer, sa.ForeignKey("medicines.id"), nullable=False),
            sa.Column("prescription_no", sa.String(60), nullable=False),
            sa.Column("patient_name", sa.String(140), nullable=False),
            sa.Column("patient_national_id", sa.String(20), nullable=False),
            sa.Column("prescriber_name", sa.String(140), nullable=False),
            sa.Column("prescriber_license", sa.String(60), nullable=True),
            sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime, nullable=True),
            sa.UniqueConstraint("sale_id", "medicine_id", name="uq_controlled_dispensing_sale_medicine"),
        )
        op.create_index("ix_controlled_dispensing_id", "controlled_dispensing", ["id"])
        op.create_index("ix_controlled_dispensing_sale_id", "controlled_dispensing", ["sale_id"])
        op.create_index("ix_controlled_dispensing_medicine_id", "controlled_dispensing", ["medicine_id"])
        op.create_index("ix_controlled_dispensing_created_at", "controlled_dispensing", ["created_at"])


def downgrade() -> None:
    op.drop_table("controlled_dispensing")
    with op.batch_alter_table("medicines") as batch:
        batch.drop_column("controlled_class")
