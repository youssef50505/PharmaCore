"""Split the backend test files into N shards of roughly equal work.

The CI jobs run the suite as parallel shards, so the run's wall time is the slowest shard and not the
average. A plain round robin over sorted file names (`awk 'NR%N==k'`) balances file counts, not work:
the test files differ by more than an order of magnitude in how many tests they hold, and on the first
measurement of the sharded pipeline one shard took 627s while another took 382s. This packs the files
from the heaviest down onto the shard with the least work so far (longest processing time first), which
is within a few percent of the best possible split for a list this size, and it is deterministic: the
same tree always produces the same shards, so a green run stays reproducible.

Weight is the number of test functions in the file (`def test_...`), with the file size as the
tie-break, so a file full of tiny tests does not count the same as a slow one.

    python scripts/ci_shard.py --shard 1 --count 6
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

TEST_DEF = re.compile(r"(?m)^\s*(?:async )?def test_")


def weight(path: Path) -> tuple[int, int]:
    """How much work a file is: its number of test functions, then its size in bytes."""
    text = path.read_text(encoding="utf-8", errors="replace")
    return len(TEST_DEF.findall(text)), path.stat().st_size


def plan(files: list[Path], count: int) -> list[list[Path]]:
    """Return `count` shards; each file appears exactly once."""
    if count < 1:
        raise ValueError("count must be at least 1")
    bins: list[list[Path]] = [[] for _ in range(count)]
    totals = [0] * count
    for path in sorted(files, key=lambda p: (weight(p), p.name), reverse=True):
        target = min(range(count), key=lambda i: (totals[i], i))
        bins[target].append(path)
        totals[target] += weight(path)[0]
    return [sorted(bin_) for bin_ in bins]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int, required=True, help="1-based shard number to print")
    parser.add_argument("--count", type=int, required=True, help="total number of shards")
    parser.add_argument("--tests", default="tests", help="directory holding test_*.py (default: tests)")
    args = parser.parse_args()
    if not 1 <= args.shard <= args.count:
        parser.error("--shard must be between 1 and --count")
    files = sorted(Path(args.tests).glob("test_*.py"))
    if not files:
        parser.error(f"no test_*.py files under {args.tests}")
    for path in plan(files, args.count)[args.shard - 1]:
        print(path.as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
