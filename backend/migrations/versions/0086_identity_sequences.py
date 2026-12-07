"""Put the Postgres identity sequences back in step with ids that were written by hand.

The seed gives sales, their lines, receipts and stock movements explicit ids, and Postgres does not move the identity
sequence when a row arrives with an explicit id. A database seeded by any build before this one therefore still has
its sequences at 1 while the tables are full, and the first stock movement the shop writes after upgrading dies on
`duplicate key value violates unique constraint "stock_movements_pkey", Key (id)=(1) already exists`. Fixing the
seed alone only helps installs that have not been seeded yet, which is why the repair lives here as well.

Idempotent: it re-reads MAX(id) and sets the sequence to MAX(id)+1, so running it on a correct database changes
nothing that matters, and on an empty table the next id is 1.
Rollback: nothing to undo - the sequence position is derived from the data, and a downgrade would put back the
collision this migration removes.
"""
from alembic import op

from app.core.sequences import sync_identity_sequences

revision = "0086_identity_sequences"
down_revision = "0084_supplier_credit_note_tax"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sync_identity_sequences(op.get_bind())


def downgrade() -> None:
    pass
