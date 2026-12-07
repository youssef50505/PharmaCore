"""An item nobody classified is flagged for a VAT review.

The catalogue's treatment default stays "shop"/"shop_default", because exemption is a declaration and not silence: a
new item nobody classified charges the shop rate, which the customer sees on the receipt and the owner corrects in a
second, instead of quietly leaving the shop exempt and under-collecting. What this revision adds is the flag that
makes the silence visible: `tax_review_needed` marks an item still carrying the default reason, so the settings
screen can count them and the till can warn.

No existing row moves and no default moves. The column is the whole change.

Rollback: the flag column is dropped; rows and defaults are untouched either way.
"""
from alembic import op
import sqlalchemy as sa

revision = "0088_medicine_tax_review_flag"
down_revision = "0087_sale_return_tax_amount"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The column is added only if it is not there already: the baseline revision builds its tables from the current
    # models, so on a database created from scratch the column exists before this revision runs and an unconditional
    # add fails with DuplicateColumn (the migration drill). The add also stays outside batch_alter_table: SQLite's
    # batch form rebuilds the table, and the models' own foreign keys make that rebuild circular.
    bind = op.get_bind()
    if "medicines" not in set(sa.inspect(bind).get_table_names()):
        return
    if "tax_review_needed" not in {c["name"] for c in sa.inspect(bind).get_columns("medicines")}:
        # sa.false(), not text("0"): PostgreSQL refuses an integer default on a boolean column
        # (DatatypeMismatch on "BOOLEAN DEFAULT 0"), and SQLite has no boolean type to disagree with.
        op.add_column("medicines", sa.Column("tax_review_needed", sa.Boolean(), nullable=False,
                                             server_default=sa.false()))


def downgrade() -> None:
    bind = op.get_bind()
    if "medicines" in set(sa.inspect(bind).get_table_names()):
        if "tax_review_needed" in {c["name"] for c in sa.inspect(bind).get_columns("medicines")}:
            with op.batch_alter_table("medicines") as batch:
                batch.drop_column("tax_review_needed")
