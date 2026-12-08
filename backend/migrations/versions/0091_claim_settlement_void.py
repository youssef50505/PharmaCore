"""A settlement the company never actually paid can be undone (#1981).

A bounced cheque, a transfer booked twice, a cash hand-over that went back: the settlement was in the books for good,
the claim it paid stayed paid, and the only way to correct it was to edit the row by hand. The row now carries
`voided_at`, `void_reason` and `voided_by`. Nothing is deleted: the settlement stays in the month it was booked in - a
closed month is never edited - and the reversal is booked in the month the void was recorded, naming the month it came
from.

All three columns are nullable: every existing settlement is a live one.
Idempotent: an existing column or index is left alone.
Rollback: `alembic downgrade 0090_return_customer` drops the index and the three columns.
"""
from alembic import op
import sqlalchemy as sa

# chains onto main's head as it stands, never onto another pull request: the workflow lane renumbers at merge time
revision = "0091_claim_settlement_void"
down_revision = "0090_return_customer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("claim_settlements")}
    # batch mode with recreate="always": SQLite would otherwise emit a bare ALTER ... ADD/DROP COLUMN, which cannot
    # carry the foreign key on voided_by
    with op.batch_alter_table("claim_settlements", recreate="always") as batch:
        if "voided_at" not in cols:
            batch.add_column(sa.Column("voided_at", sa.DateTime(), nullable=True))
        if "void_reason" not in cols:
            batch.add_column(sa.Column("void_reason", sa.String(length=255), nullable=False, server_default=""))
        if "voided_by" not in cols:
            batch.add_column(sa.Column("voided_by", sa.Integer(),
                                       sa.ForeignKey("users.id", name="fk_claim_settlements_voided_by"), nullable=True))
    if "ix_claim_settlements_voided_at" not in {i["name"] for i in sa.inspect(bind).get_indexes("claim_settlements")}:
        op.create_index("ix_claim_settlements_voided_at", "claim_settlements", ["voided_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "ix_claim_settlements_voided_at" in {i["name"] for i in sa.inspect(bind).get_indexes("claim_settlements")}:
        op.drop_index("ix_claim_settlements_voided_at", table_name="claim_settlements")
    cols = {c["name"] for c in sa.inspect(bind).get_columns("claim_settlements")}
    with op.batch_alter_table("claim_settlements", recreate="always") as batch:
        if "voided_by" in cols:
            batch.drop_constraint("fk_claim_settlements_voided_by", type_="foreignkey")
            batch.drop_column("voided_by")
        for name in ("void_reason", "voided_at"):
            if name in cols:
                batch.drop_column(name)
