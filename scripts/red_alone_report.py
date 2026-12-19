"""Say which test files are red when each one runs by itself, and fail when any are.

`tests-alone` runs every test file in its own database and, when a file fails, writes its name to
`RED_ALONE-<shard>.txt` in the shard's artifact. The report job is what turns those files into a verdict.

It used to download every shard artifact with `merge-multiple: true`, which puts eight files named
`RED_ALONE.txt` on one path: the last one wins, and on 2026-12-08 the last one was an empty shard. The job then
printed "No file is red alone." and exited 0 while five files were red (run 47983503852). A guard that passes
because of a filename collision is worse than no guard, because the summary it writes is exactly what a healthy
run looks like.

So the artifacts are no longer merged, and the names carry the shard. This script reads every `RED_ALONE*.txt`
under the download directory, unions them, prints the list, writes it to the step summary, and exits 1 when there
is anything in it.

Usage:
    python3 scripts/red_alone_report.py --dir alone-out
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

RED_PATTERN = "RED_ALONE*.txt"


def red_files(root: Path) -> list[str]:
    """Every file named red alone, once, sorted, from every shard artifact under ``root``.

    A missing directory is not a pass: no artifacts means the sweep did not run, and that has to look different
    from a sweep that found nothing.
    """
    if not root.is_dir():
        raise FileNotFoundError(f"{root} does not exist: the shard artifacts were not downloaded")
    names: set[str] = set()
    for path in sorted(root.rglob(RED_PATTERN)):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            name = line.strip()
            if name:
                names.add(name)
    return sorted(names)


def summary_markdown(names: list[str], artifacts: int) -> str:
    """The step summary: the verdict, then the list."""
    lines = ["## RG-42: every test file, run by itself", ""]
    lines.append(
        "**A file that is red alone is a product defect until proven otherwise** - not flaky, not a test "
        "problem. To dismiss one, name the cause (a fixture that lives in another file, a service that is not "
        "there) in the issue that tracks it."
    )
    lines.append("")
    if names:
        lines += [f"### {len(names)} file(s) red alone, from {artifacts} shard artifact(s)", "", "```"]
        lines += names
        lines += ["```", ""]
    else:
        lines += [f"No file is red alone, from {artifacts} shard artifact(s).", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report the files that are red when run alone.")
    parser.add_argument("--dir", default="alone-out", help="directory holding the downloaded shard artifacts")
    args = parser.parse_args(argv)

    root = Path(args.dir)
    try:
        names = red_files(root)
    except FileNotFoundError as err:
        print(f"::error::{err}", file=sys.stderr)
        return 2

    artifacts = len(list(root.rglob(RED_PATTERN)))
    body = summary_markdown(names, artifacts)
    print(body)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(body + "\n")

    if not names:
        return 0
    print(f"{len(names)} file(s) red alone: {', '.join(names)}", file=sys.stderr)
    return 1


if __name__ == "__main__":  # pragma: no cover - the workflow runs it
    raise SystemExit(main())
