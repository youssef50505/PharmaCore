"""Decide whether the commit this run is building is still the tip of its branch.

A push to main gets its own concurrency group keyed by the commit, so a queued run is never cancelled by the next
merge (ci.yml's header explains why that is not negotiable). That fixed a real bug and left a cost: with a merge
every few minutes most queued runs are for heads that are no longer main, and each one asks for the full 28-job
matrix. On 2026-12-06, 13 of 26 queued runs were for heads that were no longer the tip, about 364 queued jobs of
work on trees nobody would ship.

This guard decides in a few seconds whether the run should do that work.

IT FAILS OPEN, AND THAT IS THE POINT. Every path that cannot establish beyond doubt that this head is no longer
the tip returns "tip" and the run does the full suite: the fetch fails, the branch ref is missing, the remote
answers with something that is not exactly one commit sha, the run's own head is not a sha, anything raises. A
guard that wrongly skips main's coverage is worse than the dead batches it removes, because nothing announces
the missing coverage: the run is green and nobody looks. Being wrong the other way costs runner slots, which is
what the queue already costs. The tests in test_deploy_files.py pin each of those failure modes to "run".
And a genuinely superseded head must still skip, or fail-open quietly becomes always-run: that is pinned too.

How it decides: `git ls-remote` against the live repository, at job time, for the branch ref. Not a cached ref,
and not the checkout (the checkout is the commit being built, so it would always agree with itself).

The race, and why it is safe: main can move between this check and the jobs that follow. If main moves after the
check said "tip", the run does the full suite on a head that is one merge behind, which is exactly what would have
happened without the guard. If main moves before the check, the check sees the new tip, this run skips, and the
newer head's own run covers the newer tree.

Events that are not a push to the branch are never gated: a pull request head is never the tip, and the scheduled
run's matrix feeds the nightly issue reporter, which must not close an issue on a matrix that never ran.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import urllib.error
import urllib.request


SHA_RE = re.compile(r"^[0-9a-f]{40}$|^[0-9a-f]{64}$")


class Unusable(RuntimeError):
    """The remote answered, but not with something this guard is willing to compare against."""


def resolve_tip(repo: str, branch: str, git: str = "git") -> str:
    """The live tip of `branch` in `repo`, or '' when the remote has no such ref.

    Anything that is not exactly one hex commit sha is `Unusable` rather than a value to compare: a proxy error
    page, a warning line, two matching refs, or a truncated sha would all compare unequal to the run's head and
    silently skip the suite. That is the failure this guard must never have.
    """
    out = subprocess.run(
        [git, "ls-remote", f"https://github.com/{repo}.git", f"refs/heads/{branch}"],
        capture_output=True, text=True, timeout=60, check=False,
    )
    if out.returncode != 0:
        raise Unusable((out.stderr or out.stdout).strip()[:200] or f"git ls-remote exited {out.returncode}")
    lines = [line for line in out.stdout.splitlines() if line.strip()]
    if not lines:
        return ""
    if len(lines) > 1:
        raise Unusable(f"the remote answered with {len(lines)} refs for {branch}, so the comparison is ambiguous")
    fields = lines[0].split()
    if not fields or not SHA_RE.match(fields[0]):
        raise Unusable(f"the remote answered with something that is not a commit sha: {lines[0].strip()[:80]!r}")
    return fields[0]


def decide(repo: str, branch: str, sha: str, event: str, git: str = "git") -> tuple[bool, str, str]:
    """(is_tip, tip, note) for this run.

    FAIL OPEN. Every path that cannot establish, beyond doubt, that this head is no longer the tip returns True, and
    the run does its full work. A guard that wrongly skips main's coverage is worse than the dead batches it removes,
    because nothing announces the missing coverage: the run is green and nobody looks. Being wrong the other way
    only costs runner slots, which is what the queue already costs.
    """
    if event != "push":
        return True, "", (f"not gated: a {event} run is not a push to {branch}, so this head is not compared to the "
                          f"tip. A pull request head is never the tip, and the scheduled matrix feeds the nightly "
                          f"issue reporter, which must not close an issue on a matrix that never ran.")
    if not SHA_RE.match(sha or ""):
        return True, "", (f"the run's head {sha!r} is not a commit sha, so there is nothing to compare; treated as "
                          f"the tip, so the run does the full suite")
    try:
        tip = resolve_tip(repo, branch, git)
    except Exception as exc:  # noqa: BLE001 - every failure here must fall back to running the suite
        return True, "", (f"could not resolve the tip of {branch} ({exc}); treated as the tip, so the run does the "
                          f"full suite")
    if not tip:
        return True, "", (f"the remote has no ref for {branch}; treated as the tip, so the run does the full suite")
    if tip == sha:
        return True, tip, f"this head is the tip of {branch}"
    return False, tip, (f"SUPERSEDED: this head is no longer the tip of {branch}. Every other job of this run is "
                        f"skipped, because the newer head contains this one and its own run does the full suite.")


def cancel_run(repo: str, run_id: str, token: str, api: str = "https://api.github.com", opener=urllib.request.urlopen):
    """Ask GitHub to cancel this run. Returns (ok, message); never raises.

    A superseded run used to skip its jobs and finish as `success`, which a reader takes for a green build of that
    commit while the tests never ran. A cancelled run cannot be read that way. The cancel also frees the slot at
    once. When the call fails (no permission, network), the caller keeps the old behaviour: the jobs skip and the
    `superseded` job says so, so a permissions problem degrades to the skip and never to a hung run.
    """
    req = urllib.request.Request(
        f"{api}/repos/{repo}/actions/runs/{run_id}/cancel", method="POST", data=b"",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"},
    )
    try:
        with opener(req, timeout=30) as resp:
            status = getattr(resp, "status", 202)
    except urllib.error.HTTPError as exc:
        return False, f"GitHub answered {exc.code} to the cancel request"
    except Exception as exc:  # noqa: BLE001 - a failed cancel must fall back to the skip, never raise
        return False, f"the cancel request failed ({type(exc).__name__}: {str(exc)[:120]})"
    if status not in (200, 202):
        return False, f"GitHub answered {status} to the cancel request"
    return True, "GitHub accepted the cancel request"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--sha", required=True, help="the commit this run is building")
    parser.add_argument("--event", default="push", help="github.event_name")
    parser.add_argument("--cancel-run-id", default="",
                        help="when the head is superseded, cancel this run through the API (needs GITHUB_TOKEN with "
                             "actions: write); on any failure the jobs skip as before")
    args = parser.parse_args(argv)

    is_tip, tip, note = decide(args.repo, args.branch, args.sha, args.event)
    value = "true" if is_tip else "false"

    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"is_tip={value}\n")

    heading = "Tip guard: this head is the tip" if is_tip else "SUPERSEDED: this head is no longer the tip"
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(f"## {heading}\n\n{note}\n\n"
                     f"- run head: `{args.sha}`\n"
                     f"- tip of `{args.branch}`: `{tip or 'not resolved'}`\n")

    print(f"is_tip={value}: {note}")
    if not is_tip and os.environ.get("GITHUB_ACTIONS"):
        print("::warning title=Superseded head::this run builds a commit that is no longer the tip; its jobs are skipped")
    if not is_tip and args.cancel_run_id:
        # Outputs and summary are already written, so if the cancel works and kills this job nothing is lost, and
        # if it does not work the `superseded` job and the skipped matrix are exactly what they were before.
        # A cancel cannot be undone the way a skip can: a run cancelled by mistake loses the verification of that
        # commit and nobody notices. So the tip is checked a second time, right before the call, and the run is
        # cancelled only if both checks say superseded. decide() fails open, so an error or a missing ref in the
        # second check reads as "tip" and the run is not cancelled.
        again_is_tip, again_tip, _ = decide(args.repo, args.branch, args.sha, args.event)
        token = os.environ.get("GITHUB_TOKEN", "")
        if again_is_tip:
            line = (f"NOT CANCELLED: the SECOND tip check, made just before the cancel, did not confirm that this head "
                    f"is superseded (it saw {again_tip or 'no usable tip'}). The first check said superseded, so the "
                    f"jobs skip as before; this run will read as success, and the `superseded` job is the only signal "
                    f"that nothing ran.")
        else:
            ok, msg = (cancel_run(args.repo, args.cancel_run_id, token) if token
                       else (False, "no GITHUB_TOKEN was provided"))
            line = (f"Cancelling this run: both tip checks agree this head is superseded, and {msg}. A cancelled run "
                    f"cannot be read as a green build." if ok else
                    f"CANCEL FAILED: {msg}. Falling back to skipping the jobs; this run will read as success, and the "
                    f"`superseded` job is the only signal that nothing ran.")
        print(line)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
                fh.write(f"\n{line}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
