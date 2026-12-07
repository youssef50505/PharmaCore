"""Each branch has its own ETA identity, and every invoice keeps the one it was issued under.

Revision ID: 0088_eta_branch_identity
Revises: 0084_supplier_credit_note_tax
Create Date: 2026-12-07

The ETA branch code and POS device serial were read from the settings table as one global value with per-branch
overrides (`eta_branch_code_2`), and nothing required a branch to have its own. Two branches with no override
therefore submitted as the same device, which ETA reads as one POS - a compliance break, not a display bug (#1727).

Now the identity lives on the branch, and the invoice carries a copy of it written at issue time: the code and the
device that were configured when the sale happened. Printing, rebuilding or re-issuing a receipt reads that copy and
never the live settings, so an old receipt can always be reconstructed exactly.

Existing sales are backfilled once from the settings that applied to their branch and marked
`eta_identity_backfilled`, so a reconstructed snapshot can never be mistaken for a real one - that difference is
exactly what an auditor asks about. Sales issued before this change keep working: an empty snapshot falls back to the
configured identity, which is what they did before.

Idempotent: columns that already exist are left alone.
Rollback: `alembic downgrade 0084_supplier_credit_note_tax` drops the five columns.
"""
from alembic import op
import sqlalchemy as sa

revision = "0088_eta_branch_identity"
down_revision = "0084_supplier_credit_note_tax"
branch_labels = None
depends_on = None


def _cols(bind, table):
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade():
    bind = op.get_bind()
    branch_cols = _cols(bind, "branches")
    if "eta_branch_code" not in branch_cols:
        op.add_column("branches", sa.Column("eta_branch_code", sa.String(30), nullable=False, server_default=""))
    if "eta_pos_serial" not in branch_cols:
        op.add_column("branches", sa.Column("eta_pos_serial", sa.String(100), nullable=False, server_default=""))
        op.create_index("ix_branches_eta_pos_serial", "branches", ["eta_pos_serial"])

    sale_cols = _cols(bind, "sales")
    if "eta_branch_code" not in sale_cols:
        op.add_column("sales", sa.Column("eta_branch_code", sa.String(30), nullable=False, server_default=""))
    if "eta_pos_serial" not in sale_cols:
        op.add_column("sales", sa.Column("eta_pos_serial", sa.String(100), nullable=False, server_default=""))
    if "eta_identity_backfilled" not in sale_cols:
        op.add_column("sales", sa.Column("eta_identity_backfilled", sa.Boolean(), nullable=False, server_default=sa.false()))

    # The buyer identity an ETA invoice needs (#1727): on the customer, and copied onto the invoice at issue time.
    cust_cols = _cols(bind, "customers")
    if "national_id" not in cust_cols:
        op.add_column("customers", sa.Column("national_id", sa.String(20), nullable=False, server_default=""))
    if "commercial_register" not in cust_cols:
        op.add_column("customers", sa.Column("commercial_register", sa.String(30), nullable=False, server_default=""))
    if "buyer_national_id" not in _cols(bind, "sales"):
        op.add_column("sales", sa.Column("buyer_national_id", sa.String(20), nullable=False, server_default=""))
    if "buyer_registration_number" not in _cols(bind, "sales"):
        op.add_column("sales", sa.Column("buyer_registration_number", sa.String(30), nullable=False, server_default=""))

    # One-time backfill from the settings that applied to each sale's branch, marked as reconstructed.
    if {"eta_pos_serial", "eta_branch_code"} <= _cols(bind, "sales"):
        bind.execute(sa.text("""
            UPDATE sales SET
              eta_branch_code = COALESCE(
                (SELECT value FROM system_settings WHERE key = 'eta_branch_code_' || sales.branch_id),
                (SELECT value FROM system_settings WHERE key = 'eta_branch_code'), ''),
              eta_pos_serial = COALESCE(
                (SELECT value FROM system_settings WHERE key = 'eta_pos_serial_' || sales.branch_id),
                (SELECT value FROM system_settings WHERE key = 'eta_pos_serial'), '')
            WHERE COALESCE(eta_branch_code, '') = '' AND COALESCE(eta_pos_serial, '') = ''
        """))
        bind.execute(sa.text("""
            UPDATE sales SET eta_identity_backfilled = true
            WHERE eta_identity_backfilled = false AND COALESCE(eta_pos_serial, '') <> ''
        """))


def downgrade():
    bind = op.get_bind()
    sale_cols = _cols(bind, "sales")
    for name in ("buyer_registration_number", "buyer_national_id", "eta_identity_backfilled",
                 "eta_pos_serial", "eta_branch_code"):
        if name in sale_cols:
            op.drop_column("sales", name)
    branch_cols = _cols(bind, "branches")
    if "eta_pos_serial" in branch_cols:
        op.drop_index("ix_branches_eta_pos_serial", table_name="branches")
        op.drop_column("branches", "eta_pos_serial")
    if "eta_branch_code" in branch_cols:
        op.drop_column("branches", "eta_branch_code")
    cust_cols = _cols(bind, "customers")
    for name in ("commercial_register", "national_id"):
        if name in cust_cols:
            op.drop_column("customers", name)
