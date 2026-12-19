#!/usr/bin/env python3
"""Ratchet on the pytest test inventory.

Why: a test file can stop running without anything going red. A file that pytest
collects zero tests from, or a file whose collected count silently drops, looks
exactly like a passing suite. This compares the collected count per file with a
committed baseline and fails on any drop, on any file that collects nothing, and
on any test file on disk that pytest does not collect at all.

The counter is pytest's, because pytest is what CI runs. A count measured under
`python -m unittest` without PHARMACORE_DEMO_DATA=1 is not comparable: 298 files
error in setUpClass there and report zero tests (measured 2026-12-07).

Usage:
    python scripts/test_inventory.py            # check (exit 1 on a regression)
    python scripts/test_inventory.py --write    # rewrite the baseline
"""
from __future__ import annotations

import collections
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
BASELINE = BACKEND / "tests" / "test_inventory_ratchet.json"


def collect() -> tuple[collections.Counter, str]:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests", "--collect-only", "-q"],
        cwd=BACKEND, capture_output=True, text=True,
    )
    counts: collections.Counter = collections.Counter()
    for line in proc.stdout.splitlines():
        if "::" not in line:
            continue
        path = line.split("::", 1)[0]
        if not path.endswith(".py"):
            continue
        # pytest prints node ids relative to its rootdir, which is the repo root here
        counts[path[len("backend/"):] if path.startswith("backend/") else path] += 1
    return counts, proc.stdout + proc.stderr


def files_on_disk() -> set[str]:
    return {f"tests/{p.name}" for p in (BACKEND / "tests").glob("test_*.py")}


def main(argv: list[str]) -> int:
    counts, raw = collect()
    if not counts:
        print("pytest collected nothing; the run itself is broken.")
        print(raw[-2000:])
        return 2

    on_disk = files_on_disk()
    baseline: dict[str, int] = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}

    if "--write" in argv:
        merged = dict(sorted({**baseline, **{f: n for f, n in counts.items()}}.items()))
        BASELINE.write_text(json.dumps(merged, indent=2, sort_keys=True) + "\n")
        print(f"baseline written: {len(merged)} files, {sum(merged.values())} tests")
        return 0

    dropped = [(f, baseline[f], counts[f]) for f in counts if f in baseline and counts[f] < baseline[f]]
    zero = sorted(f for f in on_disk if counts.get(f, 0) == 0)
    unseen = sorted(f for f in on_disk if f not in counts)
    missing = sorted(f for f in baseline if f not in counts)
    raised = [(f, baseline[f], counts[f]) for f in counts if f in baseline and counts[f] > baseline[f]]
    new = sorted(f for f in counts if f not in baseline)

    total = sum(counts.values())
    print(f"collected {total} tests in {len(counts)} files")

    if raised or new:
        print("\ntests added (update the baseline to lock them in):")
        for f, old, now in raised:
            print(f"  + {f}: {old} -> {now}")
        for f in new:
            print(f"  + {f}: new file, {counts[f]} tests")

    problems = False
    if dropped:
        problems = True
        print("\nREGRESSION - a file collects fewer tests than the baseline:")
        for f, old, now in dropped:
            print(f"  - {f}: {old} -> {now}")
    if zero or unseen or missing:
        problems = True
        print("\nBROKEN - a test file contributes no tests to the run:")
        for f in zero + unseen:
            print(f"  ! {f} (on disk, collects nothing)")
        for f in missing:
            print(f"  ! {f} (in the baseline, gone from the run)")

    if problems:
        print("\nA test file that runs zero tests is not coverage. Fix it, or if the")
        print("reduction is deliberate, rewrite the baseline in the same commit.")
        return 1
    print("\nno regressions")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
