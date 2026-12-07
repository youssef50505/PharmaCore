"""An item nobody classified is exempt and flagged for a VAT review.

The catalogue's treatment default moves from `shop` to `exempt`, because a pharmacy's catalogue is medicines and
medicines are exempt in Egypt (Law 67/2016, ETA's statement of 18 November 2019, e-invoice T1/V003). The old default
was a money defect rather than a caution: the moment a shop recorded its rate, every item nobody had classified was
taxed at that rate - the whole catalogue flipping to taxable, and the monthly return with it.

Exemption is still a declaration, not silence, so the default is made visible instead of assumed: `tax_review_needed`
flags every item that nobody chose a treatment for, the settings screen counts them, and classifying an item clears
its flag. Rows that existed before this revision are exactly such items - nobody chose anything, because the column
is new - so they move to exempt and are flagged, one row each, and the owner can make any of them taxable by hand.

Rollback: the flag column is dropped and the default moves back to `shop`. The rows that moved stay exempt: a
downgrade cannot tell which of them an owner classified after this revision, and moving them back would tax a
catalogue nobody touched.
"""
from alembic import op
import sqlalchemy as sa

revision = "0088_medicine_tax_review_flag"
down_revision = "0087_sale_return_tax_amount"
branch_labels = None
depends_on = None

EXEMPT = "vat_exempt_medicine"


def _columns(bind):
    if "medicines" not in set(sa.inspect(bind).get_table_names()):
        return None
    return {c["name"] for c in sa.inspect(bind).get_columns("medicines")}


def upgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind)
    if columns is None:
        return
    if "tax_review_needed" not in columns:
        # sa.true(), not text("1"): PostgreSQL refuses an integer default on a boolean column
        # (DatatypeMismatch on "BOOLEAN DEFAULT 0"), and SQLite has no boolean type to disagree with.
        op.add_column("medicines", sa.Column("tax_review_needed", sa.Boolean(), nullable=False,
                                             server_default=sa.true()))
    # The default itself. PostgreSQL can move it in place; SQLite cannot alter a column default without rebuilding a
    # table whose own foreign keys make the rebuild circular (the reason the column add above stays outside batch
    # mode). A SQLite database built from the current models already carries the new default, and every ORM insert
    # sends its own value, so only an upgraded SQLite file keeps the old DDL default.
    #
    # Remaining risk, stated rather than closed: that upgraded file still holds the old default in `sqlite_master`.
    # Nothing in the code reaches it today - every writer of a medicine row is the ORM (the catalogue import
    # included), and this revision has already moved every row that existed. A new raw insert must name the
    # treatment itself, or it inherits a default this revision could not change.
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE medicines ALTER COLUMN tax_treatment SET DEFAULT 'exempt'")
        op.execute(f"ALTER TABLE medicines ALTER COLUMN tax_reason_code SET DEFAULT '{EXEMPT}'")
    # Every row that exists was never classified: the column is new, so nothing chose `shop` on purpose. The WHERE
    # keeps a row somebody classified by hand after this revision from being moved again.
    op.execute(
        "UPDATE medicines SET tax_treatment = 'exempt', tax_reason_code = '%s', tax_review_needed = TRUE "
        "WHERE tax_treatment = 'shop' AND tax_reason_code = 'shop_default'" % EXEMPT
    )


def downgrade() -> None:
    bind = op.get_bind()
    columns = _columns(bind)
    if columns is None:
        return
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE medicines ALTER COLUMN tax_treatment SET DEFAULT 'shop'")
        op.execute("ALTER TABLE medicines ALTER COLUMN tax_reason_code SET DEFAULT 'shop_default'")
    if "tax_review_needed" in columns:
        with op.batch_alter_table("medicines") as batch:
            batch.drop_column("tax_review_needed")
