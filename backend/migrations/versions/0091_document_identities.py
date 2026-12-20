"""the identity a document was issued under, frozen once (#2245, #2462)

Revision ID: 0091_document_identities
Revises: 0090_return_customer

One table, no backfill: a document issued before it existed cannot have its identity recovered, so those papers keep
printing the current settings and say so on the page. The write happens in the transaction that creates the document
(app/shared/document_identity.py:freeze_identity), so a document without its row is not a state this migration can
leave behind.
"""
import sqlalchemy as sa
from alembic import op

revision = "0091_document_identities"
down_revision = "0090_return_customer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A database the application has already built from the models has this table, and a database that predates it
    # does not: the drill and the test suite run this migration over both. Creating it blindly fails the first case
    # with "table document_identities already exists", the same reason 0088 inspects before adding its column.
    if "document_identities" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "document_identities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_type", sa.String(length=40), nullable=False),
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("shop_name_ar", sa.String(length=200), nullable=False),
        sa.Column("shop_name_en", sa.String(length=200), nullable=False),
        sa.Column("tax_number", sa.String(length=60), nullable=False),
        sa.Column("phone", sa.String(length=60), nullable=False),
        sa.Column("eta_rin", sa.String(length=60), nullable=False),
        sa.Column("activity_code", sa.String(length=20), nullable=False),
        sa.Column("pos_serial", sa.String(length=100), nullable=False),
        sa.Column("branch_code", sa.String(length=20), nullable=False),
        sa.Column("branch_governorate", sa.String(length=100), nullable=False),
        sa.Column("branch_region_city", sa.String(length=100), nullable=False),
        sa.Column("branch_street", sa.String(length=200), nullable=False),
        sa.Column("branch_building", sa.String(length=40), nullable=False),
        sa.Column("branch_postal_code", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("document_type", "document_id", name="uq_document_identities_document"),
    )
    op.create_index("ix_document_identities_id", "document_identities", ["id"])


def downgrade() -> None:
    if "document_identities" in sa.inspect(op.get_bind()).get_table_names():
        op.drop_table("document_identities")
