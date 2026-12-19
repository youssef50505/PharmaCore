"""The red-alone report fails when any shard reports a red file, and stays quiet when none does.

On 2026-12-08 the report job printed "No file is red alone." and exited 0 while five files were red, because the
shard artifacts were merged into one directory and eight files named RED_ALONE.txt landed on one path. The tests
here are the two the guard rule asks for, plus the exact case that hid the reds: an empty shard next to a shard
that has one.
"""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("red_alone_report", ROOT / "scripts" / "red_alone_report.py")
report = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(report)


def shard(root: Path, number: int, names: list[str]) -> Path:
    """One downloaded artifact, the way `download-artifact` leaves it: its own directory."""
    path = root / f"alone-{number}"
    path.mkdir(parents=True, exist_ok=True)
    (path / f"RED_ALONE-{number}.txt").write_text("\n".join(names) + ("\n" if names else ""), encoding="utf-8")
    return path


class ItFiresWhenAShardReportsARedFile(unittest.TestCase):
    def test_one_red_file_is_reported_and_the_job_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shard(root, 5, ["tests/test_concurrency_races.py"])
            self.assertEqual(report.red_files(root), ["tests/test_concurrency_races.py"])
            self.assertEqual(report.main(["--dir", str(root)]), 1)


class ItStaysSilentWhenNoShardReportsOne(unittest.TestCase):
    def test_every_shard_empty_is_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for number in (1, 2, 3):
                shard(root, number, [])
            self.assertEqual(report.red_files(root), [])
            self.assertEqual(report.main(["--dir", str(root)]), 0)


class AnEmptyShardCannotHideARedOne(unittest.TestCase):
    def test_the_union_survives_an_empty_shard_next_to_a_red_one(self):
        # This is the shape that reported "No file is red alone": the empty shard's file was the one that
        # survived the merge. Reading every artifact separately cannot lose it.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shard(root, 1, ["tests/test_sale_receipt_language.py"])
            shard(root, 8, [])
            self.assertEqual(report.red_files(root), ["tests/test_sale_receipt_language.py"])
            self.assertEqual(report.main(["--dir", str(root)]), 1)

    def test_a_file_named_by_two_shards_is_reported_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shard(root, 2, ["tests/test_backup_postgres.py"])
            shard(root, 6, ["tests/test_backup_postgres.py"])
            self.assertEqual(report.red_files(root), ["tests/test_backup_postgres.py"])


class NoArtifactsIsNotAPass(unittest.TestCase):
    def test_a_missing_directory_fails_loudly(self):
        self.assertEqual(report.main(["--dir", "/tmp/does-not-exist-alone-out"]), 2)


if __name__ == "__main__":
    unittest.main()
