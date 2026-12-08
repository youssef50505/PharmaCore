"""Dispatch a scheduled workflow GitHub never created.

On 2026-12-08 nothing scheduled ran in this repo for fourteen hours. The last scheduled run of any workflow was
CodeQL at 2026-12-07T18:29Z; the 15-minute stuck-run watchdog, the 00:00Z CI matrix, the 03:17Z Nightly backend
suite and the 22:00Z tests-alone sweep all created nothing. The crons were still in the files and the API still
reported every workflow active, so the scheduler simply stopped delivering, and nothing in the repo noticed: a
schedule that does not run looks exactly like a schedule with nothing to do.

This sweep runs inside the stuck-run watchdog, every 15 minutes, and asks one question per schedule it cares
about: was a run of this workflow created since its most recent scheduled fire time, minus a grace window? A run
that is queued, in progress, completed or cancelled all count as an answer - the question is "has one been
created", not "did one finish" - so a slow queue cannot turn one missed cron into a storm of duplicates. When
there is no run at all, the workflow is dispatched on main and the record says so.

A dispatch that does not come back 2xx fails this job and writes the reason to the step summary. A watchdog that
silently fails to dispatch is indistinguishable from a scheduler that silently fails to run, and we would be back
here in a week wondering which one it was.

Usage:
    GH_TOKEN=... GITHUB_REPOSITORY=owner/repo python3 scripts/dispatch_missing_schedule.py [--dry-run]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Iterable, NamedTuple

API = "https://api.github.com"
USER_AGENT = "pharmacore-dispatch-missing-schedule"
DEFAULT_REF = "main"
DEFAULT_OPS_ISSUE = "745"

# The events that answer "the scheduled work happened". A push run of the same workflow does not: see
# created_times() for why CodeQL's push scan is not its nightly whole-tree scan.
SCHEDULE_EVENTS = ("schedule", "workflow_dispatch")


class Schedule(NamedTuple):
    """A workflow whose cron is worth policing, and how long after the fire a run is still believable."""

    file: str
    name: str
    hour: int  # UTC
    minute: int  # UTC
    grace_minutes: int = 90


# The three schedules that carry work a pull request cannot carry: the whole backend suite as one process, the
# whole-tree CodeQL scan, and the sweep that runs every spec file on its own. ci.yml's own cron is not here
# because the merge lane already runs that matrix on every push to main.
SCHEDULES: tuple[Schedule, ...] = (
    Schedule("nightly.yml", "Nightly", 3, 17),
    Schedule("tests-alone.yml", "tests alone", 22, 0),
    Schedule("codeql.yml", "CodeQL", 0, 0),
)


def parse_ts(value: str | None) -> dt.datetime | None:
    """Parse a GitHub timestamp into an aware UTC datetime."""
    if not value:
        return None
    try:
        stamp = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=dt.timezone.utc)
    return stamp.astimezone(dt.timezone.utc)


def last_fire(now: dt.datetime, hour: int, minute: int) -> dt.datetime:
    """The most recent time this daily cron should have fired, at or before ``now``."""
    candidate = now.astimezone(dt.timezone.utc).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate > now:
        candidate -= dt.timedelta(days=1)
    return candidate


def window_start(schedule: Schedule, now: dt.datetime) -> dt.datetime:
    """Runs created at or after this instant are an answer; anything older is not."""
    return last_fire(now, schedule.hour, schedule.minute) - dt.timedelta(minutes=schedule.grace_minutes)


def created_times(runs: Iterable[dict], events: Iterable[str] = SCHEDULE_EVENTS) -> list[dt.datetime]:
    """Every scheduled run's creation time, whatever its status.

    Two filters, and both matter:

    *Status is not one of them.* Queued, in progress, completed and cancelled all answer "a run was created".
    Filtering on success is how a sweep turns one missed cron into a dispatch every fifteen minutes: a queued
    run has not finished, so a status filter would not see it, and the next sweep would dispatch again.

    *Event is.* CodeQL runs on every push to main as well as on its cron, but a push run analyses only the
    language that merge touched; it is not the whole-tree scan the cron exists for. Counting push runs would let
    a busy main satisfy a schedule that never fired. A run this sweep dispatches arrives as
    ``workflow_dispatch``, so the sweep's own recovery still counts.
    """
    wanted = set(events)
    times: list[dt.datetime] = []
    for run in runs:
        event = run.get("event")
        if event is not None and event not in wanted:
            continue
        stamp = parse_ts(run.get("created_at"))
        if stamp is not None:
            times.append(stamp)
    return times


def missing(schedule: Schedule, run_times: Iterable[dt.datetime], now: dt.datetime) -> bool:
    """True when no run of this workflow was created since its last fire (minus the grace window)."""
    start = window_start(schedule, now)
    return not any(stamp >= start for stamp in run_times)


def summary_markdown(results: list[dict]) -> str:
    """The step summary: what was checked, what was dispatched, and anything that failed."""
    lines = [
        "### Dispatch a scheduled workflow the scheduler skipped",
        "",
        "| workflow | cron (UTC) | last fire (UTC) | runs since the window opened | action |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in results:
        cron = f"{row['schedule'].hour:02d}:{row['schedule'].minute:02d} daily"
        fire = row["window_start"].strftime("%Y-%m-%dT%H:%MZ")
        action = row["action"]
        lines.append(f"| `{row['schedule'].file}` | {cron} | {fire} | {row['runs_seen']} | {action} |")
    failures = [row for row in results if row.get("error")]
    if failures:
        lines += ["", "**Dispatch failed.** A schedule with no run and no dispatch is work that silently stopped:", ""]
        for row in failures:
            lines.append(f"- `{row['schedule'].file}`: {row['error']}")
    return "\n".join(lines)


def request(url: str, token: str, method: str = "GET", payload: dict | None = None) -> tuple[int, bytes]:
    """One API call. The body is returned whatever the status, so a failure can be quoted."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()
    except urllib.error.URLError as err:
        return 0, str(err.reason).encode()


def runs_since(repo: str, schedule: Schedule, token: str) -> list[dict]:
    """The newest runs of one workflow, newest first, as the API lists them."""
    status, body = request(f"{API}/repos/{repo}/actions/workflows/{schedule.file}/runs?per_page=30", token)
    if status != 200:
        raise RuntimeError(f"listing runs of {schedule.file} failed with HTTP {status}: {body[:200]!r}")
    return json.loads(body).get("workflow_runs", [])


def dispatch(repo: str, schedule: Schedule, token: str, ref: str = DEFAULT_REF) -> str | None:
    """Dispatch the workflow on ``ref``. Returns None on success, or the reason it failed."""
    status, body = request(
        f"{API}/repos/{repo}/actions/workflows/{schedule.file}/dispatches", token, method="POST", payload={"ref": ref}
    )
    if status in (201, 202, 204):
        return None
    text = body[:200].decode(errors="replace")
    return f"HTTP {status} {text}"


def comment_on_issue(repo: str, issue: str, token: str, body: str) -> bool:
    """Record the dispatch on the ops issue, the same way the cancellation sweep records its work."""
    status, _ = request(
        f"{API}/repos/{repo}/issues/{issue}/comments", token, method="POST", payload={"body": body}
    )
    return status in (200, 201)


def dispatch_report(rows: list[dict], ref: str) -> str:
    """The ops-issue comment for the dispatches this sweep made."""
    dispatched = [row for row in rows if row["action"].startswith("dispatched")]
    failed = [row for row in rows if row.get("error")]
    lines = [
        f"**Scheduled-workflow dispatch**: {len(dispatched)} workflow(s) dispatched on `{ref}` because the "
        "scheduler created no run for them.",
        "",
        "| workflow | last fire (UTC) | result |",
        "| --- | --- | --- |",
    ]
    for row in rows:
        if not row["action"].startswith("dispatched"):
            continue
        lines.append(
            f"| `{row['schedule'].file}` | {row['window_start'].strftime('%Y-%m-%dT%H:%MZ')} | {row['action']} |"
        )
    if failed:
        lines += ["", "Failed to dispatch, which fails the watchdog job itself:"]
        lines += [f"- `{row['schedule'].file}`: {row['error']}" for row in failed]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dispatch scheduled workflows GitHub never created.")
    parser.add_argument("--dry-run", action="store_true", help="report what would be dispatched, change nothing")
    parser.add_argument("--now", default="", help="ISO instant to judge the schedules against (default: now)")
    parser.add_argument("--ref", default=DEFAULT_REF, help="branch to dispatch on (default: main)")
    args = parser.parse_args(argv)

    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    issue = os.environ.get("OPS_ISSUE", DEFAULT_OPS_ISSUE).strip()
    if not token or not repo:
        print("GH_TOKEN and GITHUB_REPOSITORY are required", file=sys.stderr)
        return 2

    now = parse_ts(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if now is None:
        print(f"--now {args.now!r} is not an ISO instant", file=sys.stderr)
        return 2

    rows: list[dict] = []
    for schedule in SCHEDULES:
        row = {"schedule": schedule, "window_start": window_start(schedule, now), "runs_seen": 0, "action": ""}
        try:
            runs = runs_since(repo, schedule, token)
        except RuntimeError as err:
            row["action"] = "could not list runs"
            row["error"] = str(err)
            rows.append(row)
            print(f"::error::{err}", file=sys.stderr)
            continue
        times = created_times(runs)
        row["runs_seen"] = sum(1 for stamp in times if stamp >= row["window_start"])
        if not missing(schedule, times, now):
            row["action"] = "already created, nothing to do"
            rows.append(row)
            continue
        if args.dry_run:
            row["action"] = f"would dispatch on {args.ref}"
            rows.append(row)
            print(f"would dispatch {schedule.file} on {args.ref}: no run since {row['window_start']}")
            continue
        error = dispatch(repo, schedule, token, args.ref)
        if error is None:
            row["action"] = f"dispatched on {args.ref}"
            print(f"dispatched {schedule.file} on {args.ref}: no run since {row['window_start']}")
        else:
            row["action"] = "dispatch FAILED"
            row["error"] = error
            print(f"::error::dispatching {schedule.file} failed: {error}", file=sys.stderr)
        rows.append(row)

    body = summary_markdown(rows)
    print(body)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(body + "\n")

    dispatched = [row for row in rows if row["action"].startswith("dispatched")]
    if dispatched and issue and not args.dry_run:
        comment_on_issue(repo, issue, token, dispatch_report(rows, args.ref))

    failures = [row for row in rows if row.get("error")]
    return 1 if failures else 0


if __name__ == "__main__":  # pragma: no cover - the workflow runs it
    raise SystemExit(main())
