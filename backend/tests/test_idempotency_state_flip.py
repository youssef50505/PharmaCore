"""A toggle sent twice with one key is one tap, not a check-in and a check-out.

`POST /api/attendance/toggle` reads the person's row and flips it: no record means check in, an open record means check
out. Nothing about the request says which one it is, so a send that lost its answer and was tapped again would put the
person back out - and the hours it writes are what payroll is computed from. The Idempotency-Key makes the retry answer
like the first attempt; this test sends the same key twice and reads the row.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_flip_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'flip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class AToggleSentTwiceIsOneTap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"cashier": ("cashier", "cash123")})
        cls.uid = cls.c.get("/api/auth/me", headers=cls.h["cashier"]).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        # the demo seed may already have a row for this cashier; the test starts from "not checked in today"
        db = SessionLocal()
        try:
            db.query(Attendance).filter(Attendance.user_id == self.uid).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    def _row(self):
        db = SessionLocal()
        try:
            return db.query(Attendance).filter(Attendance.user_id == self.uid).order_by(Attendance.id.desc()).first()
        finally:
            db.close()

    def test_the_same_key_answers_the_same_way_and_the_row_does_not_flip_back(self):
        headers = dict(self.h["cashier"])
        headers["Idempotency-Key"] = "flip-test-key-1"
        first = self.c.post("/api/attendance/toggle", headers=headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["action"], "checked_in", first.text)
        row = self._row()
        self.assertIsNotNone(row, "no attendance row after a check-in")
        self.assertIsNone(row.check_out, "the check-in row is already closed")

        # the same send again, as a client that never saw the first answer would do it
        again = self.c.post("/api/attendance/toggle", headers=headers)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json(), first.json(), "the retry was not answered with the first attempt's answer")
        self.assertEqual(again.headers.get("Idempotent-Replayed"), "true")
        row = self._row()
        self.assertIsNone(row.check_out, "the retry flipped the person back out")

        # a new key is a new tap: that one is the check-out, as the person intended
        headers["Idempotency-Key"] = "flip-test-key-2"
        third = self.c.post("/api/attendance/toggle", headers=headers)
        self.assertEqual(third.status_code, 200, third.text)
        self.assertEqual(third.json()["action"], "checked_out", third.text)
        self.assertIsNotNone(self._row().check_out)


if __name__ == "__main__":
    unittest.main()
