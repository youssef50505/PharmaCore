"""Pharmacy innovations: shortage_requests table, medicine egs_tax_code, and sales ETA columns.

Revision ID: 0014_pharmacy_innovations
Revises: 0013_high_load_indexes
Create Date: 2026-11-27

Idempotent upgrade/downgrade for Shortage Radar (سجل النواقص) and ETA E-Receipt / ZATCA TLV fields.
"""
from alembic import op
import sqlalchemy as sa

revision = "0014_pharmacy_innovations"
down_revision = "0013_high_load_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if not insp.has_table("shortage_requests"):
        op.create_table(
            "shortage_requests",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("branch_id", sa.Integer(), sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("medicine_id", sa.Integer(), sa.ForeignKey("medicines.id"), nullable=True),
            sa.Column("item_name", sa.String(160), nullable=False),
            sa.Column("customer_name", sa.String(140), nullable=True),
            sa.Column("customer_phone", sa.String(40), nullable=True),
            sa.Column("requested_qty", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column("notes", sa.String(255), nullable=True),
            sa.Column("status", sa.String(20), nullable=True),
            sa.Column("recorded_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("work_sessions.id", ondelete="RESTRICT"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.Column("fulfilled_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_shortage_requests_id", "shortage_requests", ["id"])
        op.create_index("ix_shortage_requests_branch_id", "shortage_requests", ["branch_id"])
        op.create_index("ix_shortage_requests_status", "shortage_requests", ["status"])
        op.create_index("ix_shortage_requests_session_id", "shortage_requests", ["session_id"])
        op.create_index("ix_shortage_requests_created_at", "shortage_requests", ["created_at"])

    med_cols = {c["name"] for c in insp.get_columns("medicines")}
    if "egs_tax_code" not in med_cols:
        op.add_column("medicines", sa.Column("egs_tax_code", sa.String(60), nullable=True))

    sale_cols = {c["name"] for c in insp.get_columns("sales")}
    if "eta_uuid" not in sale_cols:
        op.add_column("sales", sa.Column("eta_uuid", sa.String(80), nullable=True))
    if "eta_status" not in sale_cols:
        op.add_column("sales", sa.Column("eta_status", sa.String(20), nullable=True))

    sale_indexes = {i["name"] for i in insp.get_indexes("sales")}
    if "ix_sales_eta_uuid" not in sale_indexes:
        op.create_index("ix_sales_eta_uuid", "sales", ["eta_uuid"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table("sales"):
        sale_indexes = {i["name"] for i in insp.get_indexes("sales")}
        if "ix_sales_eta_uuid" in sale_indexes:
            op.drop_index("ix_sales_eta_uuid", table_name="sales")
        sale_cols = {c["name"] for c in insp.get_columns("sales")}
        drop_sale = [c for c in ("eta_status", "eta_uuid") if c in sale_cols]
        if drop_sale:
            with op.batch_alter_table("sales") as batch:
                for c in drop_sale:
                    batch.drop_column(c)

    if insp.has_table("medicines"):
        med_cols = {c["name"] for c in insp.get_columns("medicines")}
        if "egs_tax_code" in med_cols:
            with op.batch_alter_table("medicines") as batch:
                batch.drop_column("egs_tax_code")

    if insp.has_table("shortage_requests"):
        op.drop_table("shortage_requests")
