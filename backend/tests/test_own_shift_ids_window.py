"""own_shift_ids can be bounded to the chart window; still-open shifts always count."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shiftwin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Shift, ShiftMember, User  # noqa: E402
from app.modules.analytics.dashboard_service import my_shift_dashboard, own_shift_ids  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

NOW = clock.now().replace(microsecond=0)


class OwnShiftIdsWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.user = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            old_closed = Shift(branch_id=br.id, opened_by=cls.user.id, opened_at=NOW - timedelta(days=60),
                               closed_at=NOW - timedelta(days=60) + timedelta(hours=8), opening_cash=0, status="closed")
            recent = Shift(branch_id=br.id, opened_by=cls.user.id, opened_at=NOW - timedelta(hours=2),
                           register_id=901, opening_cash=0, status="open")
            old_open = Shift(branch_id=br.id, opened_by=cls.user.id, opened_at=NOW - timedelta(days=90),
                             register_id=902, opening_cash=0, status="open")
            db.add_all([old_closed, recent, old_open])
            db.flush()
            cls.old_closed_id, cls.recent_id, cls.old_open_id = old_closed.id, recent.id, old_open.id
            db.commit()
            cls.user_id = cls.user.id
        finally:
            db.close()

    def ids(self, since=None):
        db = SessionLocal()
        try:
            return own_shift_ids(db, db.query(User).get(self.user_id), since=since)
        finally:
            db.close()

    def test_unbounded_lists_every_shift(self):
        ids = self.ids()
        for sid in (self.old_closed_id, self.recent_id, self.old_open_id):
            self.assertIn(sid, ids)

    def test_bounded_drops_old_closed_but_keeps_old_open(self):
        ids = self.ids(since=NOW - timedelta(days=14))
        self.assertNotIn(self.old_closed_id, ids)
        self.assertIn(self.recent_id, ids)
        self.assertIn(self.old_open_id, ids)  # still open: its drawer can take sales today

    def test_membership_is_bounded_too(self):
        db = SessionLocal()
        try:
            u = db.query(User).get(self.user_id)
            br = db.query(Branch).order_by(Branch.id).first()
            # opened by another user; admin takes part as a member
            other = User(username="shiftwin_other", full_name_en="Other", full_name_ar="آخر", password_hash=u.password_hash, role="owner", is_active=True)
            db.add(other)
            db.flush()
            old_member = Shift(branch_id=br.id, opened_by=other.id, opened_at=NOW - timedelta(days=60),
                               closed_at=NOW - timedelta(days=60) + timedelta(hours=8), opening_cash=0, status="closed")
            db.add(old_member)
            db.flush()
            db.add(ShiftMember(shift_id=old_member.id, user_id=u.id))
            db.commit()
            ids = own_shift_ids(db, u, since=NOW - timedelta(days=14))
            self.assertNotIn(old_member.id, ids)
            ids = own_shift_ids(db, u)
            self.assertIn(old_member.id, ids)
        finally:
            db.close()

    def test_dashboard_runs_bounded(self):
        db = SessionLocal()
        try:
            u = db.query(User).get(self.user_id)
            out = my_shift_dashboard(db, u, "daily")
            self.assertEqual(out["role_view"], "shift")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
