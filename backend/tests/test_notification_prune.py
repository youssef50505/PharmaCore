import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="pharmacore_prune_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'prune.db').as_posix()}"

from datetime import timedelta

from app.core import clock
from app.core.database import Base, SessionLocal, engine
from app.models import Notification
from app.modules.platform.alerts import prune_old_notifications


Base.metadata.create_all(bind=engine)


def _add(db, age_days, title):
    db.add(Notification(title_en=title, title_ar=title, message_en="m", message_ar="m",
                        created_at=clock.now() - timedelta(days=age_days)))


def test_prune_drops_only_rows_older_than_90_days():
    db = SessionLocal()
    try:
        db.query(Notification).delete()
        _add(db, 200, "old1")
        _add(db, 91, "old2")
        _add(db, 89, "recent")
        _add(db, 0, "today")
        db.commit()
        assert prune_old_notifications(db) == 2
        left = sorted(n.title_en for n in db.query(Notification).all())
        assert left == ["recent", "today"]
        assert prune_old_notifications(db) == 0
    finally:
        db.query(Notification).delete()
        db.commit()
        db.close()
