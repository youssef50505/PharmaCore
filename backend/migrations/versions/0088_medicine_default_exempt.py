"""A new medicine is exempt until someone says otherwise.

Egypt exempts medicines from VAT (Law 67 of 2016; ETA's statement of 18 November 2019), so the safe default in a
pharmacy product is exempt. A new item used to inherit the shop rate, which meant a medicine added at the till charged
VAT on an exempt good before anyone had chosen anything.

The default moves; **no existing row moves**. A row still carrying "shop" was classified under the old default, and
reclassifying it here would silently rewrite the VAT it has been charging and the receipts it has printed. The
add-item screen shows the field, so the owner sees what a new item will be and can correct one that is not a medicine.

Rollback: the defaults go back to "shop"/"shop_default"; rows are untouched either way.
"""
from alembic import op
import sqlalchemy as sa

revision = "0088_medicine_default_exempt"
down_revision = "0087_sale_return_tax_amount"
branch_labels = None
depends_on = None


def _set_defaults(treatment: str, reason: str) -> None:
    with op.batch_alter_table("medicines") as batch:
        batch.alter_column("tax_treatment", server_default=treatment, existing_type=sa.String(8),
                           existing_nullable=False)
        batch.alter_column("tax_reason_code", server_default=reason, existing_type=sa.String(32),
                           existing_nullable=False)


def upgrade() -> None:
    _set_defaults("exempt", "vat_exempt_medicine")
    # a default nobody chose is flagged rather than trusted: an item created by an import or by a caller that sent
    # no treatment carries this until someone classifies it, and the settings screen counts them
    with op.batch_alter_table("medicines") as batch:
        batch.add_column(sa.Column("tax_review_needed", sa.Boolean(), nullable=False,
                                   server_default=sa.text("0")))


def downgrade() -> None:
    with op.batch_alter_table("medicines") as batch:
        batch.drop_column("tax_review_needed")
    _set_defaults("shop", "shop_default")
