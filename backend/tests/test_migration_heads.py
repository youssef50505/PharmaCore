"""The migration history keeps one head, and the check that guards it actually fails on two.

Two heads mean `alembic upgrade head` refuses, so a deploy stops at the migration step even when every
test on the branch passed.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "backend" / "scripts" / "check_single_alembic_head.py"

MIGRATION = '''"""synthetic"""
revision = "{revision}"
down_revision = {down}


def upgrade() -> None:
    pass
'''


def write(directory: Path, name: str, revision: str, down) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(MIGRATION.format(revision=revision, down=repr(down)))


class MigrationHeads(unittest.TestCase):
    def run_check(self, versions: Path):
        return subprocess.run([sys.executable, str(SCRIPT), str(versions)], capture_output=True, text=True)

    def test_the_repository_has_exactly_one_head(self):
        result = self.run_check(ROOT / "backend" / "migrations" / "versions")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 head(s)", result.stdout)

    def test_two_heads_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            versions = Path(tmp)
            write(versions, "0001_base.py", "0001", None)
            write(versions, "0002_left.py", "0002", "0001")
            write(versions, "0003_right.py", "0003", "0001")
            result = self.run_check(versions)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("2 alembic heads", result.stderr)

    def test_a_merged_history_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            versions = Path(tmp)
            write(versions, "0001_base.py", "0001", None)
            write(versions, "0002_left.py", "0002", "0001")
            write(versions, "0003_right.py", "0003", "0001")
            write(versions, "0004_merge.py", "0004", ("0002", "0003"))
            result = self.run_check(versions)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("0004", result.stdout)

    def test_an_unknown_parent_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            versions = Path(tmp)
            write(versions, "0001_base.py", "0001", "0099")
            result = self.run_check(versions)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("unknown revision", result.stderr)

    def test_a_revision_id_longer_than_the_version_column_is_refused(self):
        """`alembic_version.version_num` is VARCHAR(32) on PostgreSQL and unbounded on SQLite (#2347).

        A 33-character id passed every local test and then failed all four postgres shards, the compose smoke and
        the migration drill at once, so the name is refused here, before it can reach a database.
        """
        with tempfile.TemporaryDirectory() as tmp:
            versions = Path(tmp)
            long_id = "0098_pricing_policy_default_price"
            self.assertEqual(33, len(long_id))
            write(versions, "0001_base.py", "0001", None)
            write(versions, "0098_long.py", long_id, "0001")
            result = self.run_check(versions)
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn("VARCHAR(32)", result.stderr)
            self.assertIn(long_id, result.stderr)

    def test_a_revision_id_of_exactly_the_column_width_passes(self):
        """32 is the last id that fits, so the guard must not refuse it."""
        with tempfile.TemporaryDirectory() as tmp:
            versions = Path(tmp)
            fitting = "0098_pricing_policy_retired_abcd"
            self.assertEqual(32, len(fitting))
            write(versions, "0001_base.py", "0001", None)
            write(versions, "0098_fits.py", fitting, "0001")
            result = self.run_check(versions)
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
