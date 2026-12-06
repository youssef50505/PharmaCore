"""A database seeded by an older build keeps its Postgres identity sequence at 1 while the table is already full.

That is not a hypothetical: the demo seed wrote sales, their lines, receipts and stock movements with explicit ids,
Postgres does not move the sequence for those, and the first stock movement the shop writes after upgrading died on
`duplicate key value violates unique constraint "stock_movements_pkey", Key (id)=(1) already exists`. The 0082
migration (and the seed itself) now re-sync the sequences, and these tests hold that repair in place.
"""
import pytest
from sqlalchemy import text

from app.core.database import IS_SQLITE, engine
from app.core.sequences import HAND_ALLOCATED_ID_TABLES, sync_identity_sequences


def test_every_table_the_seed_fills_by_hand_is_covered():
    # the seed hands out ids for these three; if a fourth table starts doing that, it has to be listed too
    assert set(HAND_ALLOCATED_ID_TABLES) == {"sales", "sale_items", "stock_movements"}


@pytest.mark.skipif(IS_SQLITE, reason="SQLite has no identity sequences; the collision is Postgres-only")
def test_a_sequence_left_behind_by_an_old_seed_stops_colliding():
    with engine.connect() as conn:
        conn.execute(text("DROP TABLE IF EXISTS seq_probe"))
        conn.execute(text("CREATE TABLE seq_probe (id SERIAL PRIMARY KEY, note TEXT)"))
        # an old seed: three rows with explicit ids, and a sequence that never moved
        conn.execute(text("INSERT INTO seq_probe (id, note) VALUES (1, 'old'), (2, 'old'), (3, 'old')"))
        conn.commit()

        # before the repair the next insert without an id collides with a seeded row
        with pytest.raises(Exception) as collision:
            conn.execute(text("INSERT INTO seq_probe (note) VALUES ('new')"))
            conn.commit()
        conn.rollback()
        assert "duplicate key" in str(collision.value).lower()

        # the repair the migration runs, then the same insert goes through
        assert sync_identity_sequences(conn, tables=["seq_probe"]) == ["seq_probe"]
        conn.commit()
        conn.execute(text("INSERT INTO seq_probe (note) VALUES ('new')"))
        conn.commit()
        assert conn.execute(text("SELECT MAX(id) FROM seq_probe")).scalar() == 4
        conn.execute(text("DROP TABLE seq_probe"))
        conn.commit()
