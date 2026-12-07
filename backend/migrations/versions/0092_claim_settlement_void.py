"""A settlement can be reversed when the money never arrived (#1981).

Cheque is one of the three accepted settlement methods, and a bounced cheque from an insurer is ordinary trade in an
Egyptian pharmacy. Before this revision `settle()` was the only writer to `claim_settlements` and to
`sale_claims.settled_amount`, and nothing decremented either: the claim stayed closed, the bank balance stayed 100.00
too high, and the next settlement could only collect the remainder, so the bounced amount was lost from the
receivable for good.

The reversal marks the row instead of deleting it: `voided_at`, `void_reason` and `voided_by_user_id` are what the
audit trail and the statement explain the missing money with. Every reader that counts settlements as money received
(the ledger's bank/drawer leg, the branch's cash total, the company statement's Received card) now skips a voided row,
and the service puts the allocated amount back on each claim.

Existing rows keep NULL, which reads as "not voided": no figure moves for anything recorded before this revision.

Rollback: `alembic downgrade 0085_line_tax_treatment` refuses while any settlement is voided, naming them. Dropping
the columns would erase why a settlement was reversed - the record that explains a hole in the receivables - so the
downgrade fails loudly instead of losing it.
"""
from alembic import op
import sqlalchemy as sa

revision = "0092_claim_settlement_void"
down_revision = "0085_line_tax_treatment"
branch_labels = None
depends_on = None

COLUMNS = (
    sa.Column("voided_at", sa.DateTime(), nullable=True),
    sa.Column("void_reason", sa.String(255), nullable=True, server_default=""),
    sa.Column("voided_by_user_id", sa.Integer(), nullable=True),
)


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "claim_settlements" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind, "claim_settlements")
    for column in COLUMNS:
        if column.name not in have:
            op.add_column("claim_settlements", column)
    op.create_index("ix_claim_settlements_voided_at", "claim_settlements", ["voided_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if "claim_settlements" not in set(sa.inspect(bind).get_table_names()):
        return
    have = _columns(bind, "claim_settlements")
    stopped = []
    if "voided_at" in have:
        stopped = [dict(r._mapping) for r in bind.execute(sa.text(
            "SELECT id, company_id, amount, void_reason FROM claim_settlements "
            "WHERE voided_at IS NOT NULL ORDER BY id LIMIT 20"
        ))]
    if stopped:
        named = ", ".join(f"#{r['id']} ({r['amount']} from company {r['company_id']}: {r['void_reason'] or 'no reason'})"
                          for r in stopped)
        raise RuntimeError(
            "Refusing to drop the settlement reversal columns: "
            f"{len(stopped)} settlement(s) are reversed and the columns hold why - {named}. "
            "Dropping them would leave the receivables with a hole nobody can explain. "
            "Stay on this revision."
        )
    idx = {i["name"] for i in sa.inspect(bind).get_indexes("claim_settlements")}
    if "ix_claim_settlements_voided_at" in idx:
        op.drop_index("ix_claim_settlements_voided_at", table_name="claim_settlements")
    for column in COLUMNS:
        if column.name in have:
            op.drop_column("claim_settlements", column.name)
