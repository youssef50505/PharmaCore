"""open_session on a half-finished setup (no branch rows) must fail with a clear 409, not a TypeError.

Issue #184. Uses a private in-memory database: the suite shares one process-wide engine,
so this test must not touch the shared schema."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.database import Base  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.auth.sessions import open_session  # noqa: E402


class OpenSessionNoBranchTests(unittest.TestCase):
    def test_no_branch_gives_clear_409(self):
        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        try:
            user = User(username="owner", password_hash="x", full_name_en="Owner", full_name_ar="مالك",
                        role="admin", is_active=True, branch_id=None)
            db.add(user)
            db.commit()
            with self.assertRaises(ApiError) as ctx:
                open_session(db, user)
            self.assertEqual(ctx.exception.status_code, 409)
            self.assertEqual(ctx.exception.code, "setup_incomplete")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
