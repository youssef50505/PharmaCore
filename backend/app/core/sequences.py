"""Keep Postgres identity sequences ahead of ids that were written by hand.

Sales and their lines carry explicit ids because a line names its sale before either row is written, and the demo
seed does the same for its receipts and stock movements. Postgres does not move the identity sequence when a row
arrives with an explicit id, so the sequence stays at 1 while the table is already full: the first row the shop
writes afterwards dies on `duplicate key value violates unique constraint "stock_movements_pkey", Key (id)=(1)
already exists`. SQLite has no sequences and needs none of this.

Two callers, and both are needed: `seed_database` (a fresh install seeds after the schema is created) and the
`0086_identity_sequences` migration (a database seeded by an older build keeps its stale sequence until something
puts it right, which is every shop that already ran the app before this fix).
"""
from sqlalchemy import text

# Every table the seed (or any other writer) fills with explicit ids. Add a table here the day it starts doing that.
HAND_ALLOCATED_ID_TABLES = ("sales", "sale_items", "stock_movements")


def sync_identity_sequences(bind, tables=None) -> list[str]:
    """Set each table's id sequence to MAX(id)+1 so the next insert without an id cannot collide.

    Safe to run on a database that is already correct (it just re-reads MAX(id)) and on an empty table (the next id
    is 1). Returns the tables it touched; on SQLite it touches nothing.
    """
    # the dialect of the connection, not the app's configured database: a migration test runs alembic against a
    # temporary SQLite file while the app's own URL may point elsewhere
    if getattr(bind.dialect, "name", "") != "postgresql":
        return []
    touched = []
    for table in (tables or HAND_ALLOCATED_ID_TABLES):
        # pg_get_serial_sequence is NULL when the column is not a serial/identity column: nothing to sync then.
        row = bind.execute(text(
            f"SELECT pg_get_serial_sequence('{table}', 'id') AS seq, COALESCE((SELECT MAX(id) FROM {table}), 0) AS max_id"
        )).first()
        if row is None or row[0] is None:
            continue
        bind.execute(text("SELECT setval(:seq, :next, false)"), {"seq": row[0], "next": int(row[1]) + 1})
        touched.append(table)
    return touched
