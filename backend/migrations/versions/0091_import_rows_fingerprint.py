"""An import is identified by its rows, not only by its bytes (#2356).

`catalog_import_runs` kept `file_sha256` and nothing else, so the guard asked "have I seen these exact bytes". The same
catalog re-exported by another spreadsheet - same rows, other line endings or other decimal formatting - arrived with a
different hash, was treated as a new file, and its opening stock was added a second time.

The fingerprint is the row set: normalised, ordered, hashed over the columns the import reads. `file_sha256` stays the
fast path for the exact file; the fingerprint is only consulted when the bytes are new.

Existing rows get "" (they predate the column) and are still found by their bytes, which is exactly what they were
applied with. Nothing is backfilled: the rows of those files are not kept, so their fingerprint cannot be rebuilt.

Idempotent: an existing column or index is left alone.
Rollback: `alembic downgrade 0090_return_customer` drops the index and the column.
"""
from alembic import op
import sqlalchemy as sa

# chains onto main's head as it stands, never onto another pull request: the workflow lane renumbers at merge time
revision = "0091_import_rows_fingerprint"
down_revision = "0090_return_customer"
branch_labels = None
depends_on = None

_TABLE = "catalog_import_runs"
_COLUMN = "rows_fingerprint"
_INDEX = "ix_catalog_import_runs_rows_fingerprint"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _COLUMN not in {c["name"] for c in inspector.get_columns(_TABLE)}:
        with op.batch_alter_table(_TABLE) as batch:
            batch.add_column(sa.Column(_COLUMN, sa.String(64), nullable=False, server_default=""))
    if _INDEX not in {i["name"] for i in sa.inspect(bind).get_indexes(_TABLE)}:
        op.create_index(_INDEX, _TABLE, [_COLUMN])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if _INDEX in {i["name"] for i in inspector.get_indexes(_TABLE)}:
        op.drop_index(_INDEX, table_name=_TABLE)
    if _COLUMN in {c["name"] for c in sa.inspect(bind).get_columns(_TABLE)}:
        with op.batch_alter_table(_TABLE) as batch:
            batch.drop_column(_COLUMN)
