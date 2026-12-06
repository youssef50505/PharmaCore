"""The drawer's previous count is picked by id, not by a nullable close time (#1570).

`last_closed_shift` feeds the next shift's opening cash, so picking the wrong row is a wrong starting figure in the
drawer. Ordering by `closed_at DESC` reads differently on the two engines: PostgreSQL puts NULLs first, SQLite last.
"""
from datetime import datetime, timedelta

from app.core.database import Base, SessionLocal, engine
from app.models import Branch, Shift, User
from app.modules.platform.seed import seed_database
from app.modules.pos.shift_lifecycle import last_closed_shift


def _seed():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    seed_database(db)
    branch = db.query(Branch).order_by(Branch.id).first()
    user = db.query(User).order_by(User.id).first()
    return db, branch.id, user.id


def _closed(db, branch_id, user_id, register_id, counted, closed_at, minutes):
    shift = Shift(
        branch_id=branch_id, register_id=register_id, opened_by=user_id,
        opened_at=datetime(2026, 12, 6, 8, 0) + timedelta(minutes=minutes),
        opening_cash=500, status="closed", closed_by=user_id, closed_at=closed_at,
        expected_cash=counted, counted_cash=counted, difference=0,
    )
    db.add(shift)
    db.flush()
    return shift


def test_the_last_count_is_the_highest_id_even_when_a_closed_row_has_no_close_time():
    db, branch_id, user_id = _seed()
    try:
        # an earlier shift closed properly, and a later one that is closed but carries no close timestamp
        older = _closed(db, branch_id, user_id, register_id=1, counted=510,
                        closed_at=datetime(2026, 12, 6, 14, 0), minutes=0)
        later = _closed(db, branch_id, user_id, register_id=1, counted=615, closed_at=None, minutes=60)
        db.commit()

        picked = last_closed_shift(db, 1)
        assert picked is not None
        # ordering by closed_at DESC would hand back `older` (its timestamp sorts before NULL on SQLite, after it on
        # PostgreSQL); the drawer's last count is the later row, whatever its close time says
        assert picked.id == later.id, f"picked shift {picked.id}, expected {later.id}"
        assert picked.counted_cash == 615
        assert older.id != picked.id
    finally:
        db.close()


def test_a_drawer_with_no_closed_count_yet_has_nothing_to_carry_over():
    db, branch_id, user_id = _seed()
    try:
        # only an open shift: no count to hand the next opener
        db.add(Shift(branch_id=branch_id, register_id=2, opened_by=user_id, opening_cash=500, status="open"))
        db.commit()
        assert last_closed_shift(db, 2) is None
    finally:
        db.close()
