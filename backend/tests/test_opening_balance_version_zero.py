"""A version-0 opening is the opening in use, not "no opening".

`current_opening()` read the highest version with `if not v`, so version 0 - the first set of books the seed
writes - was falsy and the opening vanished: the seed stored it, nothing read it, and the balance sheet came back
`balanced: true` with the opening missing entirely (#2397). This pins the boundary: 0 is a version, None is absence.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ob0_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import OpeningBalance  # noqa: E402
from app.modules.finance.ledger import current_opening  # noqa: E402


class VersionZeroOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(OpeningBalance).delete()
            db.commit()
        finally:
            db.close()

    def test_a_version_zero_opening_is_read_back(self):
        db = SessionLocal()
        try:
            db.add(OpeningBalance(version=0, as_of=date(2026, 12, 1), account="1000", amount=500.0, note="first books"))
            db.commit()
            op = current_opening(db)
            self.assertIsNotNone(op, "version 0 was read as 'no opening', so the seed's opening entry is invisible")
            self.assertEqual(op["version"], 0)
            self.assertEqual(str(op["amounts"]["1000"]), "500.00")
        finally:
            db.close()

    def test_the_highest_version_still_wins_over_zero(self):
        db = SessionLocal()
        try:
            db.add(OpeningBalance(version=0, as_of=date(2026, 12, 1), account="1000", amount=500.0))
            db.add(OpeningBalance(version=3, as_of=date(2026, 12, 5), account="1000", amount=900.0))
            db.commit()
            op = current_opening(db)
            self.assertEqual(op["version"], 3)
            self.assertEqual(str(op["amounts"]["1000"]), "900.00")
        finally:
            db.close()

    def test_no_rows_is_still_none(self):
        db = SessionLocal()
        try:
            self.assertIsNone(current_opening(db))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
