"""sale ETA identity frozen at issuance (#2025)

A sale keeps the ETA branch code, tax number and POS serial it was issued with, so editing the settings tomorrow
cannot rewrite the identity on an invoice the customer already holds. Empty on sales issued before this revision:
those still print from the settings, which is the behaviour they were issued under.

The revision id is numbered at merge, one above main's head (0087_sale_return_tax_amount), so it never chains onto
another open pull request.
"""
from alembic import op
import sqlalchemy as sa

revision = "0088_sale_eta_identity"
down_revision = "0087_sale_return_tax_amount"
branch_labels = None
depends_on = None

COLUMNS = ("eta_branch_code", "eta_tax_number", "eta_pos_serial")


def _present() -> set[str]:
    # 0001_baseline creates every table from the current models (Base.metadata.create_all), so on a fresh database
    # these columns already exist before this revision runs. Adding one again raises "duplicate column" on SQLite and
    # Postgres alike, and the upgrade stops with nothing to show for it. Same guard as 0055_po_tax_amount / 0087.
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("sales")}


def upgrade() -> None:
    present = _present()
    for name in COLUMNS:
        if name in present:
            continue
        op.add_column("sales", sa.Column(name, sa.String(length=40), nullable=False, server_default=""))


def downgrade() -> None:
    present = _present()
    for name in reversed(COLUMNS):
        if name not in present:
            continue
        op.drop_column("sales", name)
