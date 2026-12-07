"""sales.print_attempts / printed_at / print_outcome: did paper come out? (#2193)

Nothing recorded that a sale's paper was printed, so a «فواتير من غير ورق» list had no column to read. Each print
attempt now leaves a mark on the sale itself: a count, when the printer confirmed paper, and the outcome of the last
attempt.

`print_attempts` is deliberately nullable: NULL means the sale was issued before this revision, when nobody was
recording - unknown. A recorded sale starts at 0 (known, never tried). Reading NULL as 0 would turn every old invoice
into "we know it was never printed", which is a claim this revision cannot make.

The revision id is numbered at merge, one above main's head at the time it was written
(0088_sale_eta_identity, #2025) so the two never form a second head; if main's head differs at merge, re-point both
`revision` and `down_revision` at that head, like 0087 itself did.
"""
from alembic import op
import sqlalchemy as sa

revision = "0089_sale_print_record"
down_revision = "0088_sale_eta_identity"
branch_labels = None
depends_on = None


def _present() -> set[str]:
    # 0001_baseline builds every table from the current models, so on a fresh database these columns already exist
    # before this revision runs. Same guard as 0055_po_tax_amount / 0087 / 0088.
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns("sales")}


def upgrade() -> None:
    present = _present()
    if "print_attempts" not in present:
        # no server_default on purpose: existing rows stay NULL (unknown), new rows get 0 from the model
        op.add_column("sales", sa.Column("print_attempts", sa.Integer(), nullable=True))
    if "printed_at" not in present:
        op.add_column("sales", sa.Column("printed_at", sa.DateTime(), nullable=True))
    if "print_outcome" not in present:
        op.add_column("sales", sa.Column("print_outcome", sa.String(length=20), nullable=False, server_default=""))


def downgrade() -> None:
    present = _present()
    for name in ("print_outcome", "printed_at", "print_attempts"):
        if name in present:
            op.drop_column("sales", name)
