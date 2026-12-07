"""A medicine knows whether its barcode was printed on the pack or generated here.

Revision ID: 0099_barcode_kind
Revises: 0098_pricing_policy_retired
Create Date: 2026-12-07

The add-medicine form used to invent a barcode shaped like a real Egyptian GTIN (622..., Egypt's GS1 prefix) with no
check digit, so a recall lookup by barcode could match a product whose box does not exist. A generated code now comes
from the same EAN-13 prefix-2 generator the importer uses, and this column keeps the two apart for good (#1737).

Existing rows keep "printed": every barcode in the catalogue today claims to be from a pack, which is what the owner
believed when it was entered. Nothing is rewritten - a wrong barcode may already be on a shelf label, so the review
lists it instead (#1737 detection).

Idempotent: a column that already exists is left alone.
Rollback: `alembic downgrade 0098_pricing_policy_retired` drops the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0099_barcode_kind"
down_revision = "0098_pricing_policy_retired"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("medicines")}
    if "barcode_kind" not in cols:
        op.add_column("medicines", sa.Column("barcode_kind", sa.String(16), nullable=False, server_default="printed"))
    if "barcode_reviewed_at" not in cols:
        op.add_column("medicines", sa.Column("barcode_reviewed_at", sa.DateTime(), nullable=True))
    if "barcode_review_action" not in cols:
        op.add_column("medicines", sa.Column("barcode_review_action", sa.String(16), nullable=True))


def downgrade():
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns("medicines")}
    if "barcode_review_action" in cols:
        op.drop_column("medicines", "barcode_review_action")
    if "barcode_reviewed_at" in cols:
        op.drop_column("medicines", "barcode_reviewed_at")
    if "barcode_kind" in cols:
        op.drop_column("medicines", "barcode_kind")
