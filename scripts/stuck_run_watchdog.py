"""Cancel CI runs whose jobs have gone quiet, and record the cancellation.

A job whose runner disappears stays in_progress with no log lines and keeps holding the queue: on 2026-12-06
two such runs held every CI slot for two hours, every log blob answered 404, and nothing said which runner had
them (see .github/workflows/ci.yml's Runner stamp). Nothing on GitHub's side reaps those jobs, and
timeout-minutes cannot fire because the runner that would enforce it is gone.

This sweep cancels a run by one of two rules, and the record says which one fired:

  rule 1  every job in progress has written no log line for STUCK_MINUTES - the runner is gone.
  rule 2  the run is past HARD_LIMIT_MINUTES (the longest job timeout, 30, plus a 20-minute margin) and still
          has jobs in progress, even though one of them is still writing - the rest of its runners are gone and
          the run can never finish.

Neither rule touches a run younger than STUCK_MINUTES. A run on main is cancelled like any other, and the
record says so.

The cancellation is never silent: the sweep posts one comment on the ops issue naming every run it cancelled
and why, and prints the same summary to its own log.

Usage:
    GH_TOKEN=... GITHUB_REPOSITORY=owner/repo OPS_ISSUE=745 python3 scripts/stuck_run_watchdog.py
"""

from __future__ import annotations

import datetime as dt
import email.utils
import json
import os
import sys
import urllib.error
import urllib.request

STUCK_MINUTES = 20
HARD_LIMIT_MINUTES = 50
API = "https://api.github.com"
USER_AGENT = "pharmacore-stuck-run-watchdog"


def parse_ts(value: str | None) -> dt.datetime | None:
    """Parse a GitHub timestamp (or an RFC 1123 Last-Modified header) into an aware UTC datetime."""
    if not value:
        return None
    text = value.strip()
    try:
        stamp = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            stamp = email.utils.parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc)


def decide(
    run: dict,
    jobs: list[dict],
    now: dt.datetime,
    stuck_minutes: int = STUCK_MINUTES,
    hard_limit_minutes: int = HARD_LIMIT_MINUTES,
) -> str | None:
    """The reason to cancel this run, or None when it must be left alone.

    ``jobs`` items carry ``status``, ``name``, ``started_at`` and ``last_log_at`` (when the runner last wrote a
    log line, None when it never wrote one). The reason starts with the rule that fired, so a reader can tell a
    run whose runners all went quiet (rule 1) from one that simply outlived the ceiling (rule 2).
    """
    created = parse_ts(run.get("created_at"))
    if created is None:
        return None
    age = now - created
    if age < dt.timedelta(minutes=stuck_minutes):
        return None
    running = [job for job in jobs if job.get("status") == "in_progress"]
    if not running:
        return None
    named = ", ".join(f"{job.get('name')} (started {job.get('started_at')})" for job in running)

    quiet = []
    for job in running:
        last_write = parse_ts(job.get("last_log_at")) or parse_ts(job.get("started_at"))
        if last_write is None or now - last_write >= dt.timedelta(minutes=stuck_minutes):
            quiet.append(job)
    if len(quiet) == len(running):
        return (
            f"rule 1 - {len(running)} job(s) in progress with no log line for {stuck_minutes}+ minutes: {named}"
        )
    if age >= dt.timedelta(minutes=hard_limit_minutes):
        minutes = int(age.total_seconds() // 60)
        return (
            f"rule 2 - the run is {minutes} minutes old, past the {hard_limit_minutes}-minute ceiling, and "
            f"{len(quiet)} of its {len(running)} job(s) in progress have written nothing: {named}"
        )
    return None


def cancellation_report(cancelled: list[tuple[dict, str]], stuck_minutes: int = STUCK_MINUTES) -> str:
    """The comment body that records what was cancelled, and why."""
    lines = [
        f"**Stuck run watchdog** cancelled {len(cancelled)} run(s). A cancelled run keeps the result it already "
        "has, so this never turns a red run green.",
        "",
        "Rule 1: every job in progress wrote no log line for "
        f"{stuck_minutes}+ minutes (the runners are gone). "
        f"Rule 2: the run is past {HARD_LIMIT_MINUTES} minutes and still has jobs in progress (part of its "
        "runners are gone, so it can never finish).",
        "",
        "| run | head | branch | why |",
        "| --- | --- | --- | --- |",
    ]
    for run, reason in cancelled:
        head = str(run.get("head_sha") or "")[:8]
        branch = run.get("head_branch") or "(no branch)"
        lines.append(
            f"| [{run.get('name', 'run')} #{run.get('id')}]({run.get('html_url', '')}) | `{head}` | "
            f"`{branch}` | {reason} |"
        )
    if any((run.get("head_branch") or "") == "main" for run, _ in cancelled):
        lines += [
            "",
            "A run on `main` is cancelled like any other: a job whose runner went away holds the queue for "
            "everyone, and the commit gets a fresh run when it is next pushed to or re-run.",
        ]
    return "\n".join(lines)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The logs endpoint answers with a redirect to the log blob; the target is what carries Last-Modified."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 - urllib protocol
        return None


def request(url: str, token: str = "", method: str = "GET") -> tuple[int, dict, bytes]:
    """One HTTP call. A pre-signed log blob URL must be called WITHOUT the token: it answers 401 otherwise."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, method=method, headers=headers)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=30) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers or {}), err.read()


def last_log_at(repo: str, job_id: int, token: str) -> str | None:
    """When the runner last wrote a log line for this job, or None when it never wrote one."""
    status, headers, _ = request(f"{API}/repos/{repo}/actions/jobs/{job_id}/logs", token)
    location = headers.get("Location") or headers.get("location")
    if status not in (301, 302, 303, 307, 308) or not location:
        return None
    blob_status, blob_headers, _ = request(location, method="HEAD")
    if blob_status != 200:
        return None
    return blob_headers.get("Last-Modified") or blob_headers.get("last-modified")


def list_runs(repo: str, token: str, pages: int = 3) -> list[dict]:
    runs: list[dict] = []
    for page in range(1, pages + 1):
        status, _, body = request(
            f"{API}/repos/{repo}/actions/runs?status=in_progress&per_page=100&page={page}", token
        )
        if status != 200:
            raise RuntimeError(f"listing runs failed with HTTP {status}: {body[:200]!r}")
        page_runs = json.loads(body).get("workflow_runs", [])
        runs.extend(page_runs)
        if len(page_runs) < 100:
            break
    return runs


def list_jobs(repo: str, run_id: int, token: str) -> list[dict]:
    status, _, body = request(f"{API}/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100", token)
    if status != 200:
        raise RuntimeError(f"listing jobs for run {run_id} failed with HTTP {status}: {body[:200]!r}")
    return json.loads(body).get("jobs", [])


def cancel_run(repo: str, run_id: int, token: str) -> bool:
    status, _, _ = request(f"{API}/repos/{repo}/actions/runs/{run_id}/cancel", token, method="POST")
    return status in (201, 202, 204)


def comment_on_issue(repo: str, issue: str, token: str, body: str) -> bool:
    req = urllib.request.Request(
        f"{API}/repos/{repo}/issues/{issue}/comments",
        data=json.dumps({"body": body}).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status in (200, 201)
    except urllib.error.HTTPError as err:
        print(f"could not comment on issue {issue}: HTTP {err.code} {err.read()[:200]!r}", file=sys.stderr)
        return False


def main(argv: list[str] | None = None) -> int:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    issue = os.environ.get("OPS_ISSUE", "745").strip()
    if not token or not repo:
        print("GH_TOKEN and GITHUB_REPOSITORY are required", file=sys.stderr)
        return 2

    now = dt.datetime.now(dt.timezone.utc)
    cancelled: list[tuple[dict, str]] = []
    for run in list_runs(repo, token):
        jobs = list_jobs(repo, run["id"], token)
        for job in jobs:
            if job.get("status") == "in_progress":
                job["last_log_at"] = last_log_at(repo, job["id"], token)
        reason = decide(run, jobs, now)
        if reason is None:
            continue
        if cancel_run(repo, run["id"], token):
            cancelled.append((run, reason))
            print(f"cancelled run {run['id']} ({run.get('head_branch')} {str(run.get('head_sha'))[:8]}): {reason}")
        else:
            print(f"could not cancel run {run['id']}", file=sys.stderr)

    if not cancelled:
        print("no stuck runs")
        return 0

    body = cancellation_report(cancelled)
    if issue:
        comment_on_issue(repo, issue, token, body)
    print(body)
    return 0


if __name__ == "__main__":  # pragma: no cover - the workflow runs it
    raise SystemExit(main())
