"""The CI shard split has to be a partition, and it has to be balanced.

A shard that repeats a file runs its tests twice; a shard that misses one drops it silently; and an
unbalanced split is what made one shard of the suite take 627s while another took 382s.
"""
import re
import subprocess
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
TESTS = BACKEND / "tests"
TEST_DEF = re.compile(r"(?m)^\s*(?:async )?def test_")


def shard(count: int, number: int) -> list[str]:
    out = subprocess.run(
        [sys.executable, "scripts/ci_shard.py", "--shard", str(number), "--count", str(count)],
        cwd=BACKEND, capture_output=True, text=True, check=True,
    )
    return [line for line in out.stdout.split() if line]


def weight(relative: str) -> int:
    return len(TEST_DEF.findall((BACKEND / relative).read_text(encoding="utf-8", errors="replace")))


class CiShard(unittest.TestCase):
    def test_every_shard_set_is_a_partition_of_the_suite(self):
        every = {p.relative_to(BACKEND).as_posix() for p in sorted(TESTS.glob("test_*.py"))}
        self.assertGreater(len(every), 100)
        for count in (1, 3, 6, 8):
            seen: list[str] = []
            for number in range(1, count + 1):
                seen.extend(shard(count, number))
            self.assertEqual(len(seen), len(set(seen)), f"{count} shards repeat a file")
            self.assertEqual(set(seen), every, f"{count} shards do not cover the suite")

    def test_the_heaviest_shard_is_close_to_the_average(self):
        for count in (4, 6):
            totals = [sum(weight(f) for f in shard(count, n)) for n in range(1, count + 1)]
            ideal = sum(totals) / count
            self.assertLessEqual(max(totals), ideal * 1.15,
                                 f"{count} shards are unbalanced: {totals}")

    def test_the_split_is_deterministic(self):
        self.assertEqual(shard(6, 3), shard(6, 3))

    def test_a_bad_shard_number_is_refused(self):
        out = subprocess.run(
            [sys.executable, "scripts/ci_shard.py", "--shard", "7", "--count", "6"],
            cwd=BACKEND, capture_output=True, text=True,
        )
        self.assertNotEqual(out.returncode, 0)


if __name__ == "__main__":
    unittest.main()
