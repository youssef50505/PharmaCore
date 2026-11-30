"""Insurance and company accounts: companies, customer policies, per-sale claims, settlements.

Revision ID: 0036_insurance_accounts
Revises: 0035_delivery_lifecycle
Create Date: 2026-11-30

Additive only: four new tables, one allocation table and sale_returns.company_part (default 0, so every existing
return is unchanged). Rollback: `alembic downgrade 0035_delivery_lifecycle` drops them again.
"""
from alembic import op
import sqlalchemy as sa

revision = "0036_insurance_accounts"
down_revision = "0035_delivery_lifecycle"
branch_labels = None
depends_on = None

M = sa.Numeric(14, 2)


def upgrade() -> None:
    bind = op.get_bind()
    names = set(sa.inspect(bind).get_table_names())
    if "insurance_companies" not in names:
        op.create_table(
            "insurance_companies",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("name_en", sa.String(140), nullable=False, unique=True),
            sa.Column("name_ar", sa.String(140)),
            sa.Column("kind", sa.String(20), nullable=False, server_default="insurer"),
            sa.Column("phone", sa.String(40)),
            sa.Column("contact_person", sa.String(140)),
            sa.Column("default_coverage_pct", M, nullable=False, server_default="0"),
            sa.Column("notes", sa.Text),
            sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime),
        )
        op.create_index("ix_insurance_companies_id", "insurance_companies", ["id"])
    if "customer_policies" not in names:
        op.create_table(
            "customer_policies",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("customer_id", sa.Integer, sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False),
            sa.Column("company_id", sa.Integer, sa.ForeignKey("insurance_companies.id"), nullable=False),
            sa.Column("member_no", sa.String(80)),
            sa.Column("coverage_pct", M),
            sa.Column("per_invoice_limit", M),
            sa.Column("valid_from", sa.Date),
            sa.Column("valid_to", sa.Date),
            sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime),
        )
        op.create_index("ix_customer_policies_id", "customer_policies", ["id"])
        op.create_index("ix_customer_policies_customer_id", "customer_policies", ["customer_id"])
        op.create_index("ix_customer_policies_company_id", "customer_policies", ["company_id"])
    if "sale_claims" not in names:
        op.create_table(
            "sale_claims",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("sale_id", sa.Integer, sa.ForeignKey("sales.id", ondelete="CASCADE"), nullable=False, unique=True),
            sa.Column("company_id", sa.Integer, sa.ForeignKey("insurance_companies.id"), nullable=False),
            sa.Column("policy_id", sa.Integer, sa.ForeignKey("customer_policies.id")),
            sa.Column("member_no", sa.String(80)),
            sa.Column("coverage_pct", M, nullable=False, server_default="0"),
            sa.Column("company_share", M, nullable=False, server_default="0"),
            sa.Column("customer_share", M, nullable=False, server_default="0"),
            sa.Column("reversed_amount", M, nullable=False, server_default="0"),
            sa.Column("settled_amount", M, nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime),
        )
        op.create_index("ix_sale_claims_id", "sale_claims", ["id"])
        op.create_index("ix_sale_claims_company_id", "sale_claims", ["company_id"])
        op.create_index("ix_sale_claims_created_at", "sale_claims", ["created_at"])
    if "claim_settlements" not in names:
        op.create_table(
            "claim_settlements",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("company_id", sa.Integer, sa.ForeignKey("insurance_companies.id"), nullable=False),
            sa.Column("amount", M, nullable=False),
            sa.Column("method", sa.String(40)),
            sa.Column("reference", sa.String(120)),
            sa.Column("note", sa.String(255)),
            sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_at", sa.DateTime),
        )
        op.create_index("ix_claim_settlements_id", "claim_settlements", ["id"])
        op.create_index("ix_claim_settlements_company_id", "claim_settlements", ["company_id"])
        op.create_index("ix_claim_settlements_created_at", "claim_settlements", ["created_at"])
    if "claim_settlement_allocations" not in names:
        op.create_table(
            "claim_settlement_allocations",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("settlement_id", sa.Integer, sa.ForeignKey("claim_settlements.id", ondelete="CASCADE"), nullable=False),
            sa.Column("claim_id", sa.Integer, sa.ForeignKey("sale_claims.id"), nullable=False),
            sa.Column("amount", M, nullable=False),
        )
        op.create_index("ix_claim_settlement_allocations_id", "claim_settlement_allocations", ["id"])
        op.create_index("ix_claim_settlement_allocations_settlement_id", "claim_settlement_allocations", ["settlement_id"])
        op.create_index("ix_claim_settlement_allocations_claim_id", "claim_settlement_allocations", ["claim_id"])

    cols = {c["name"] for c in sa.inspect(bind).get_columns("sale_returns")}
    if "company_part" not in cols:
        op.add_column("sale_returns", sa.Column("company_part", M, nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("sale_returns") as batch:
        batch.drop_column("company_part")
    for t in ("claim_settlement_allocations", "claim_settlements", "sale_claims", "customer_policies", "insurance_companies"):
        op.drop_table(t)
