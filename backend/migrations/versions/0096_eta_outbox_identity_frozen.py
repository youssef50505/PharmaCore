"""The outbox records whether a submission was built from the identity frozen at issue (#2593).

The document sent to ETA was built from `get_settings_dict(db)` at build time, so the seller block it carried was
whatever the shop called itself at that moment - and the outbox retries, so an invoice that failed tonight could be
submitted next week under next week's identity, while the paper in the customer's hand kept the identity the invoice
was issued under. The queue builds from the frozen row now (`document_identities`); this column is how a submission
that had no frozen row - a document written before that table existed - is visible instead of looking issued under
an identity it never had.

Every row that exists when this runs was built from live settings, so all of them are marked false: none of them can
prove which identity it used. Rows written after this carry true unless their document had no frozen row.

Rollback drops the column. The payloads are untouched, so the queue keeps sending exactly what it stored.
"""
from alembic import op
import sqlalchemy as sa

revision = "0096_eta_outbox_identity_frozen"
down_revision = "0095_return_request_shift"
branch_labels = None
depends_on = None

_TABLE = "eta_outbox"


def upgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns(_TABLE)}
    if "identity_frozen" not in cols:
        with op.batch_alter_table(_TABLE) as batch:
            batch.add_column(sa.Column("identity_frozen", sa.Boolean(), nullable=False,
                                       server_default=sa.text("true")))
    # every receipt already in the queue was built from live settings: mark it, so the owner sees which submissions
    # cannot prove the identity they carry
    bind.execute(sa.text(f"UPDATE {_TABLE} SET identity_frozen = :v").bindparams(v=False))


def downgrade() -> None:
    bind = op.get_bind()
    cols = {c["name"] for c in sa.inspect(bind).get_columns(_TABLE)}
    if "identity_frozen" not in cols:
        return
    with op.batch_alter_table(_TABLE) as batch:
        batch.drop_column("identity_frozen")
