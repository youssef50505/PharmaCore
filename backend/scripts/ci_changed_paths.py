"""Which paths a CI run actually has to cover.

The CI lane used to spend the same 17 jobs on a one-line docs change as on a change to the sale path: every job took a
runner, and with a dozen pull requests open the queue - not the code - was the bottleneck (28 jobs per run against a
40-runner concurrency, so about nineteen runs an hour no matter how fast each job was). This script answers one
question for the `changes` job: does this run have anything under `backend/`, `frontend/`, `desktop/`, or a docker
file to cover?

It answers fail-open, deliberately. A path that is not positively identified as irrelevant to a build - a root
`pyproject.toml`, a new top-level directory, a workflow file - sets `run_all`, and every job runs. "Scanning nothing"
is only allowed when every changed path is positively identified as something that cannot affect a build: docs and
markdown. A push to main and the nightly run always answer `run_all`: "main is green" has to mean the whole matrix ran
on that commit, and that is what this flag protects.

The classification is a pure function of the path list (`classify`), so the tests drive it directly rather than
through git.

Usage, from the `changes` job:

    python backend/scripts/ci_changed_paths.py --event pull_request --base <sha> --head <sha>

Writes `backend=`, `frontend=`, `desktop=`, `docker=`, `run_all=` to $GITHUB_OUTPUT (or to stdout with --print).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

BACKEND_PREFIX = "backend/"
FRONTEND_PREFIX = "frontend/"
DESKTOP_PREFIX = "desktop/"

# Everything a build or a deploy reads that is not under one of the three trees.
DOCKER_PREFIXES = ("deploy/", "docker/")
DOCKER_FILES = {
    "Dockerfile",
    "Dockerfile.backend",
    "Dockerfile.frontend",
    "docker-compose.yml",
    "docker-compose.yaml",
    "docker-compose.ci.yml",
    ".dockerignore",
}

# The only paths that are positively known to be unable to affect a build.
IRRELEVANT_PREFIXES = ("docs/",)
IRRELEVANT_SUFFIXES = (".md",)
IRRELEVANT_FILES = {"LICENSE", "LICENSE.md", ".gitignore", "CODEOWNERS", ".github/CODEOWNERS"}

CI_PREFIX = ".github/"
CI_SCRIPT_PREFIX = "backend/scripts/ci_"


def classify(paths: list[str]) -> dict[str, bool]:
    """The flags for one diff. Pure: no git, no environment, no clock."""
    paths = [p.strip() for p in paths if p and p.strip()]
    if not paths:
        # Nothing to look at is not the same as nothing to run: an unreadable diff runs everything.
        return {"backend": True, "frontend": True, "desktop": True, "docker": True, "run_all": True}

    backend = any(p.startswith(BACKEND_PREFIX) for p in paths)
    frontend = any(p.startswith(FRONTEND_PREFIX) for p in paths)
    desktop = any(p.startswith(DESKTOP_PREFIX) for p in paths)
    docker = any(p in DOCKER_FILES or p.startswith(DOCKER_PREFIXES) for p in paths)
    ci = any(p.startswith(CI_PREFIX) or p.startswith(CI_SCRIPT_PREFIX) for p in paths)

    def known(p: str) -> bool:
        return (
            p.startswith(BACKEND_PREFIX)
            or p.startswith(FRONTEND_PREFIX)
            or p.startswith(DESKTOP_PREFIX)
            or p in DOCKER_FILES
            or p.startswith(DOCKER_PREFIXES)
        )

    def irrelevant(p: str) -> bool:
        return p in IRRELEVANT_FILES or p.startswith(IRRELEVANT_PREFIXES) or p.endswith(IRRELEVANT_SUFFIXES)

    # Fail open: one path nobody classified, or a workflow change, and every job runs.
    run_all = ci or any(not known(p) and not irrelevant(p) for p in paths)
    return {"backend": backend, "frontend": frontend, "desktop": desktop, "docker": docker, "run_all": run_all}


def changed_paths(base: str, head: str) -> list[str] | None:
    """The paths between two commits, or None when git cannot answer."""
    if not base or not head or set(base) == {"0"}:
        return None
    for args in (
        ["git", "diff", "--name-only", f"{base}...{head}"],
        ["git", "diff", "--name-only", base, head],
    ):
        try:
            out = subprocess.run(args, capture_output=True, text=True, check=True).stdout
        except (subprocess.CalledProcessError, OSError):
            continue
        return [line for line in out.splitlines() if line.strip()]
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    parser.add_argument("--base", default="")
    parser.add_argument("--head", default="")
    parser.add_argument("--print", action="store_true", dest="to_stdout")
    args = parser.parse_args(argv)

    # A push to main and the nightly run always cover the whole matrix: "main is green" has to mean it ran.
    if args.event not in ("pull_request", "merge_group"):
        flags = {"backend": True, "frontend": True, "desktop": True, "docker": True, "run_all": True}
        reason = f"event {args.event or 'unknown'} runs the full matrix"
    else:
        paths = changed_paths(args.base, args.head)
        if paths is None:
            flags = classify([])
            reason = "the diff could not be read, so every job runs"
        else:
            flags = classify(paths)
            reason = f"{len(paths)} changed path(s)"

    lines = [f"{key}={str(value).lower()}" for key, value in flags.items()]
    summary = ", ".join(lines)
    print(f"ci_changed_paths: {reason}: {summary}")

    if args.to_stdout:
        print("\n".join(lines))
    else:
        target = os.environ.get("GITHUB_OUTPUT")
        if not target:
            print("ci_changed_paths: GITHUB_OUTPUT is not set; run with --print to see the flags", file=sys.stderr)
            return 2
        with open(target, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
