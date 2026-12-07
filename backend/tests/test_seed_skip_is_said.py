"""Startup must not claim demo data is on when the seed will not run.

A database that already holds a branch is never seeded: `seed_database` returns before it reads the demo flag, so a
second start with PHARMACORE_DEMO_DATA=1 leaves an empty pharmacy and logs only the known-passwords warning. The QA
report that found this read "demo_data=True" and an empty /api/medicines, which is the misleading half: the flag was
on, the dataset was not there, and nothing said so (D-demo-seed-skip).
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seed_skip_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seedskip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, User  # noqa: E402
from app.modules.platform.seed import (  # noqa: E402
    demo_data_state,
    demo_seed_notice,
    seed_database,
)


class SeedSkipIsSaid(unittest.TestCase):
    def setUp(self):
        # a fresh schema per test, the way test_seed_production.py does it: on PostgreSQL a plain row delete
        # leaves the sequences where they were, so a hardcoded id from an earlier test would not exist
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def _demo_on(self):
        return patch.dict(os.environ, {"PHARMACORE_DEMO_DATA": "1"})

    def _seeded_once(self):
        """The state a first headless start leaves behind: one branch and one owner, no catalogue."""
        db = SessionLocal()
        branch = Branch(name_en="Main Branch", name_ar="الفرع الرئيسي", code="BR-MAIN-01", is_main=True)
        db.add(branch)
        db.flush()
        db.add(User(username="admin", full_name_en="Owner", full_name_ar="المدير العام", password_hash="x",
                    role="admin", branch_id=branch.id))  # the id the database assigned, never a literal
        db.commit()
        db.close()

    def test_a_database_that_already_has_a_branch_reports_the_skip_not_a_silent_return(self):
        self._demo_on().start()
        self.addCleanup(patch.stopall)
        self._seeded_once()
        db = SessionLocal()
        try:
            result = seed_database(db)
        finally:
            db.close()
        self.assertIsInstance(result, dict, "the caller cannot say what happened if the seed returns nothing")
        self.assertEqual(result["status"], "skipped_existing_data")
        self.assertEqual(result["branch_name"], "Main Branch")
        self.assertIn("branch_id", result)
        self.assertEqual(result["medicines"], 0)

    def test_the_notice_names_what_made_it_skip_and_the_way_out(self):
        self._demo_on().start()
        self.addCleanup(patch.stopall)
        self._seeded_once()
        db = SessionLocal()
        try:
            notice = demo_seed_notice(seed_database(db))
        finally:
            db.close()
        self.assertTrue(notice)
        self.assertIn("Main Branch", notice)
        self.assertIn("already", notice.lower())
        self.assertIn("POST /api/admin/reset-demo-data", notice, "the reset path has to be in the message itself")

    def test_the_startup_line_does_not_say_demo_data_is_on_when_it_was_ignored(self):
        self._demo_on().start()
        self.addCleanup(patch.stopall)
        self._seeded_once()
        db = SessionLocal()
        try:
            result = seed_database(db)
        finally:
            db.close()
        state = demo_data_state(result, flag_on=True)
        self.assertNotIn(state, ("on", "True", "true"))
        self.assertIn("ignored", state)

    def test_an_empty_database_still_seeds_and_says_what_it_wrote(self):
        self._demo_on().start()
        self.addCleanup(patch.stopall)
        db = SessionLocal()
        try:
            result = seed_database(db)
            medicines = db.query(Medicine).count()
        finally:
            db.close()
        self.assertEqual(result["status"], "seeded")
        self.assertEqual(result["medicines"], medicines)
        # 21, not 20: the seed gained one non-medicine line (Sunscreen SPF50) so a fresh install has a taxable
        # subject - the 20 medicines are exempt, a cosmetic is not. The count is the seeded catalogue's size.
        self.assertEqual(medicines, 21)
        self.assertEqual(demo_data_state(result, flag_on=True), "on")

    def test_with_the_flag_off_the_state_is_off(self):
        self._demo_on().start()
        self.addCleanup(patch.stopall)
        db = SessionLocal()
        try:
            result = seed_database(db)
        finally:
            db.close()
        self.assertEqual(demo_data_state(result, flag_on=False), "off")


if __name__ == "__main__":
    unittest.main()
