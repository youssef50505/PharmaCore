"""Catalog import: GTIN and official price on medicines, import run log, price history.

Revision ID: 0015_catalog_import
Revises: 0014_pharmacy_innovations
Create Date: 2026-11-27

New nullable columns and two new tables only: no existing data changes. Idempotent like 0014.
"""
from alembic import op
import sqlalchemy as sa

revision = "0015_catalog_import"
down_revision = "0014_pharmacy_innovations"
branch_labels = None
depends_on = None

PRICE = sa.Numeric(14, 4)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    cols = {c["name"] for c in insp.get_columns("medicines")}
    for name, typ in (("gtin", sa.String(14)), ("official_price", PRICE), ("official_price_updated_at", sa.DateTime())):
        if name not in cols:
            op.add_column("medicines", sa.Column(name, typ, nullable=True))
    if "uq_medicines_gtin" not in {i["name"] for i in sa.inspect(bind).get_indexes("medicines")}:
        op.create_index("uq_medicines_gtin", "medicines", ["gtin"], unique=True)

    if not insp.has_table("catalog_import_runs"):
        op.create_table(
            "catalog_import_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("filename", sa.String(200), nullable=True),
            sa.Column("file_sha256", sa.String(64), nullable=False),
            sa.Column("options", sa.Text(), nullable=True),
            sa.Column("rows_total", sa.Integer(), nullable=True),
            sa.Column("created_count", sa.Integer(), nullable=True),
            sa.Column("updated_count", sa.Integer(), nullable=True),
            sa.Column("unchanged_count", sa.Integer(), nullable=True),
            sa.Column("skipped_count", sa.Integer(), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("source_label", sa.String(160), nullable=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("username", sa.String(60), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_catalog_import_runs_id", "catalog_import_runs", ["id"])
        op.create_index("ix_catalog_import_runs_kind", "catalog_import_runs", ["kind"])
        op.create_index("ix_catalog_import_runs_file_sha256", "catalog_import_runs", ["file_sha256"])
        op.create_index("ix_catalog_import_runs_created_at", "catalog_import_runs", ["created_at"])

    if not insp.has_table("medicine_price_history"):
        op.create_table(
            "medicine_price_history",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("medicine_id", sa.Integer(), sa.ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False),
            sa.Column("batch_id", sa.Integer(), sa.ForeignKey("medicine_batches.id", ondelete="SET NULL"), nullable=True),
            sa.Column("field", sa.String(30), nullable=False),
            sa.Column("old_value", PRICE, nullable=True),
            sa.Column("new_value", PRICE, nullable=False),
            sa.Column("rule", sa.String(20), nullable=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("catalog_import_runs.id", ondelete="SET NULL"), nullable=True),
            sa.Column("effective_date", sa.Date(), nullable=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=True),
        )
        op.create_index("ix_medicine_price_history_id", "medicine_price_history", ["id"])
        op.create_index("ix_price_history_medicine_created", "medicine_price_history", ["medicine_id", "created_at"])
        op.create_index("ix_medicine_price_history_run_id", "medicine_price_history", ["run_id"])
        op.create_index("ix_medicine_price_history_created_at", "medicine_price_history", ["created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("medicine_price_history"):
        op.drop_table("medicine_price_history")
    if insp.has_table("catalog_import_runs"):
        op.drop_table("catalog_import_runs")
    if insp.has_table("medicines"):
        if "uq_medicines_gtin" in {i["name"] for i in insp.get_indexes("medicines")}:
            op.drop_index("uq_medicines_gtin", table_name="medicines")
        cols = {c["name"] for c in insp.get_columns("medicines")}
        drop = [c for c in ("official_price_updated_at", "official_price", "gtin") if c in cols]
        if drop:
            with op.batch_alter_table("medicines") as batch:
                for c in drop:
                    batch.drop_column(c)
