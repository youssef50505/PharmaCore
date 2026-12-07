"""Say whether a fan-in check over a matrix of shards passed, failed, or has no verdict at all.

A fan-in job reads the shards it needs and answers for them. It used to answer with two states: the shards
passed, or the check is red. That made a cancelled shard read as a failed test, and a cancelled shard is not a
failed test - no test reported anything. Whoever read the run went looking for a bug that was never tested for,
and the pull request had no verdict either way.

So there are three answers:

    passed        every shard succeeded, or was skipped because nothing it covers changed
    failed        at least one shard actually failed
    inconclusive  a shard was cancelled or never finished, so the suite has no verdict

`inconclusive` is not green: the merge gate refuses it. It is not `failed` either, and the message says how many
shards it covers, so the answer to it is a re-run, not a bug hunt.

    python backend/scripts/ci_shard_verdict.py --repo owner/name --run-id 12345 \
        --prefix "backend tests (py3.12 shard"
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.request

PASSED = "passed"
FAILED = "failed"
INCONCLUSIVE = "inconclusive"

FAIL_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})
PENDING = frozenset({"queued", "in_progress", "waiting", "requested", "pending"})


def verdict(jobs: list[dict]) -> tuple[str, str]:
    """(state, message) for the shard jobs of one run. Pure: no network, no clock, no environment."""
    if not jobs:
        return INCONCLUSIVE, "inconclusive: no shard job was found for this run, so the suite has no verdict"

    total = len(jobs)
    passed = [j for j in jobs if j.get("conclusion") == "success"]
    skipped = [j for j in jobs if j.get("conclusion") == "skipped"]
    cancelled = [j for j in jobs if j.get("conclusion") == "cancelled"]
    failed = [j for j in jobs if j.get("conclusion") in FAIL_CONCLUSIONS]
    pending = [j for j in jobs if j.get("conclusion") is None or j.get("status") in PENDING]

    if failed:
        names = ", ".join(sorted(str(j.get("name", "?")) for j in failed))
        also = f"; {len(cancelled)} more cancelled" if cancelled else ""
        return FAILED, f"failed: {len(failed)} of {total} shards failed ({names}){also}"

    if cancelled or pending:
        n = len(cancelled) + len(pending)
        what = "cancelled" if not pending else "cancelled or never finished"
        return INCONCLUSIVE, (
            f"inconclusive: {n} of {total} shards {what}; {len(passed)} passed, {len(skipped)} skipped. "
            "No test failed here and nothing here is green either: re-run the job to get a verdict"
        )

    return PASSED, f"passed: {len(passed)} of {total} shards passed, {len(skipped)} skipped"


def fetch_jobs(repo: str, run_id: str, token: str | None, prefix: str) -> list[dict]:
    """The run's jobs whose name starts with `prefix`, across every page."""
    out: list[dict] = []
    page = 1
    while True:
        url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100&page={page}"
        headers = {"Accept": "application/vnd.github+json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
        batch = data.get("jobs") or []
        out += [j for j in batch if str(j.get("name", "")).startswith(prefix)]
        if len(batch) < 100:
            return out
        page += 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="owner/name, as in $GITHUB_REPOSITORY")
    parser.add_argument("--run-id", required=True, help="this run, as in $GITHUB_RUN_ID")
    parser.add_argument("--prefix", required=True, help="the shard jobs' name prefix")
    args = parser.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    try:
        jobs = fetch_jobs(args.repo, args.run_id, token, args.prefix)
    except Exception as exc:  # any failure to read is "no verdict", never "passed"
        state, message = INCONCLUSIVE, (
            f"inconclusive: this run's jobs could not be read ({exc.__class__.__name__}), "
            "so the suite has no verdict")
    else:
        state, message = verdict(jobs)

    print(f"::error::{message}" if state != PASSED else message)
    return 0 if state == PASSED else 1


if __name__ == "__main__":
    raise SystemExit(main())
