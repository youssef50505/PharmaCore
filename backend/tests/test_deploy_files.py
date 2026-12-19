"""Deployment files stay consistent: the API image's pg client matches the database image, the API runs as a
non-root user with a healthcheck, data, backups and the database each have a named volume, and the CI workflow installs
what each job runs and stays bounded, and the web server sends one set of security headers."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "backend" / "Dockerfile").read_text()
COMPOSE = (ROOT / "docker-compose.yml").read_text()
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
CODEQL = (ROOT / ".github" / "workflows" / "codeql.yml").read_text()
NIGHTLY = (ROOT / ".github" / "workflows" / "nightly.yml").read_text()
STAGING = (ROOT / ".github" / "workflows" / "staging.yml").read_text()
NGINX = (ROOT / "frontend" / "nginx.conf").read_text()
GUARD_SCRIPT = (ROOT / "backend" / "scripts" / "ci_tip_guard.py").read_text()
CADDY = (ROOT / "deploy" / "Caddyfile").read_text()


# A container keeps its log for as long as it lives unless the compose file caps it. The compose stack is the
# setup a pharmacy leaves running for months, the API logs every request, and the disk the log grows on is the same
# disk PostgreSQL writes to: when it fills, the database stops accepting writes and the stack is down at a pharmacy.
LOG_CAP = re.compile(
    r"logging:\n"
    r"\s+driver: json-file\n"
    r"\s+options:\n"
    r'\s+max-size: "?(?P<size>\d+[mMgG])"?\n'
    r'\s+max-file: "?(?P<files>\d+)"?'
)


def services(compose_text: str) -> dict[str, str]:
    """The service blocks of a compose file, keyed by name, as text."""
    body = compose_text.split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    return dict(re.findall(r"(?m)^  ([a-z][\w-]*):\n(.*?)(?=^  [a-z][\w-]*:\n|\Z)", body, re.S))


def services_without_a_log_cap(compose_text: str) -> list[str]:
    """The services whose container log nothing caps, so the daemon keeps every line of it forever."""
    return [name for name, block in services(compose_text).items() if not LOG_CAP.search(block)]


class DeployFiles(unittest.TestCase):
    def test_pg_client_major_matches_db_image(self):
        db_major = re.search(r"image:\s*postgres:(\d+)", COMPOSE)
        client_major = re.search(r"ARG PG_MAJOR=(\d+)", DOCKERFILE)
        self.assertTrue(db_major and client_major)
        self.assertEqual(db_major.group(1), client_major.group(1))
        self.assertIn("postgresql-client-${PG_MAJOR}", DOCKERFILE)
        self.assertNotRegex(DOCKERFILE, r"install[^\n]*\bpostgresql-client\b(?!-)")

    def test_api_runs_as_non_root_with_healthcheck(self):
        self.assertRegex(DOCKERFILE, r"(?m)^USER pharmacore$")
        self.assertNotRegex(DOCKERFILE, r"(?m)^USER root")
        self.assertIn("HEALTHCHECK", DOCKERFILE)
        self.assertIn("/api/health", DOCKERFILE)

    def test_volumes(self):
        for v in ("pgdata:/var/lib/postgresql/data", "backups:/srv/backend/backups", "appdata:/srv/backend/data"):
            self.assertIn(v, COMPOSE)
        tail = COMPOSE[COMPOSE.rindex("\nvolumes:"):]
        for name in ("pgdata:", "backups:", "appdata:"):
            self.assertIn(name, tail)

    def test_healthchecks_on_db_and_web_and_ordering(self):
        self.assertEqual(COMPOSE.count("healthcheck:"), 2)
        self.assertIn("condition: service_healthy", COMPOSE)
        self.assertIn("service_healthy", COMPOSE.split("web:")[1].split("caddy:")[0])

    def test_every_service_caps_its_container_log(self):
        """A log nothing caps grows until the disk PostgreSQL writes to is full.

        Docker's default json-file driver keeps every line for the life of the container, and the API logs every
        request. On a server left running for months the disk fills slowly and then the database stops accepting
        writes - at a pharmacy, with nobody watching a server log. 10 MB x 3 files per service bounds a year of
        ordinary use at tens of megabytes, and `docker compose logs` still shows the recent past, which is what
        anyone debugs with.
        """
        self.assertEqual(services_without_a_log_cap(COMPOSE), [], "these services keep their container log forever")
        for name, block in services(COMPOSE).items():
            found = LOG_CAP.search(block)
            self.assertEqual(found.group("size").lower(), "10m", f"service '{name}' has an unexpected log cap")
            self.assertEqual(found.group("files"), "3", f"service '{name}' keeps an unexpected number of log files")

    def test_a_service_that_lost_its_cap_is_named(self):
        """The smallest case the guard must catch: one service drops the block, the other three keep it."""
        cap = ("    logging:\n      driver: json-file\n      options:\n"
               '        max-size: "10m"\n        max-file: "3"\n')
        self.assertEqual(COMPOSE.count(cap), 4, "the log cap is not written the same way in all four services")
        self.assertEqual(services_without_a_log_cap(COMPOSE.replace(cap, "", 1)), ["db"])


class CiWorkflow(unittest.TestCase):
    """A job that runs pytest needs pytest installed, and no job may run unbounded."""

    # The names branch protection requires. The backend name is a fan-in job over the suite shards, so a
    # shard that fails leaves its required name skipped instead of green. There is deliberately no py3.13
    # fan-in: it was never a required context, its three shards report their own results, and a summary job
    # created only after its shards finish enters the back of a deep queue (see the test below).
    REQUIRED_CHECKS = ("backend (py3.12)", "frontend", "frontend-tests", "desktop", "compose-smoke",
                       "installer-unsigned")

    # The one job-level condition allowed besides the allow-lists below: the tip guard. It never names an event,
    # so the matrix still expands and every required context still appears on the commit; what it skips is the
    # work on a head that is no longer main, and that run says so in its own job list.
    TIP_GATE = "needs.tip-guard.outputs.is_tip == 'true'"

    # A path gate: the tip guard, then the flags the `changes` job answers. It must always include `run_all`, which is
    # what keeps the gate fail-open - a change nobody classified runs the whole matrix instead of nothing.
    PATH_GATE = re.compile(
        re.escape(TIP_GATE) + r" && \(needs\.changes\.outputs\.\w+ == 'true'( \|\| needs\.changes\.outputs\.\w+ == 'true')*\)"
    )

    def jobs(self) -> dict[str, str]:
        body = CI.split("\njobs:\n", 1)[1]
        blocks = re.findall(r"(?m)^  ([A-Za-z][\w-]*):\n(.*?)(?=^  [A-Za-z][\w-]*:\n|\Z)", body, re.S)
        self.assertTrue(blocks, "could not parse jobs out of ci.yml")
        return {name: text for name, text in blocks}

    def job_for_check(self, check: str) -> str:
        """The job whose check-run carries this name: its own `name:`, or the job id when it has none."""
        for job_id, text in self.jobs().items():
            found = re.search(r"(?m)^    name: (.+)$", text)
            if (found and found.group(1).strip() == check) or job_id == check:
                return text
        self.fail(f"no CI job reports the required check '{check}'")

    def test_the_money_zero_guard_runs_when_only_the_frontend_changed(self):
        """The guard reads frontend/src but lives in the backend suite, so a frontend-only diff used to skip it.

        #1708 put `Number(ret.refund_amount ?? 0)` in POSReceiptModal.tsx and every check on that pull request was
        green: the `changes` job answers backend=false for a diff under frontend/, so the shards that carry the guard
        never started, and the guard that names that exact line did not run. A guard that skips the diff it is about
        is a file that always says OK, so it gets its own job, gated on the frontend and gated fail-open like the rest.
        """
        job = self.jobs().get("guards")
        self.assertIsNotNone(job, "no 'guards' job: a frontend-only pull request skips the money-zero guard")
        self.assertIn("needs.changes.outputs.frontend == 'true'", job)
        self.assertIn("needs.changes.outputs.run_all == 'true'", job)
        self.assertIn("test_no_fabricated_money_zero.py", job)
        self.assertNotIn("services:", job, "the money-zero guard needs no service: it reads files")

    def test_every_job_that_runs_pytest_installs_the_test_dependencies(self):
        for name, job in self.jobs().items():
            if "pytest" in job:
                self.assertIn("requirements-dev.txt", job,
                              f"CI job '{name}' runs pytest without installing backend/requirements-dev.txt")

    def test_the_desktop_job_checks_the_packaging_manifest(self):
        """The Windows installer is only built on a tag, on a Windows runner, so every path electron-builder
        reads is unproven on a pull request: a renamed icon or a moved NSIS include merges green and fails at
        release time. The manifest check runs in the desktop job instead."""
        job = self.jobs()["desktop"]
        self.assertIn("verify-packaging-manifest.mjs", job, "the desktop job must check the packaging manifest")

    def test_every_job_is_bounded_and_the_token_is_read_only(self):
        self.assertRegex(CI, r"(?m)^permissions:\n\s+contents: read")
        for name, job in self.jobs().items():
            self.assertRegex(job, r"(?m)^    timeout-minutes: \d+", f"CI job '{name}' has no timeout-minutes")

    def test_the_postgres_suite_logs_a_lock_wait(self):
        """A statement waiting on a lock is silent on a default postgres service: log_lock_waits is off.

        A shard that hangs on a lock it never gets then produces a job log with nothing in it, which is
        how a whole 30-minute shard used to pass with no evidence in it. The shard turns log_lock_waits on
        cluster-wide before any test connects, with a one-second deadlock_timeout, so the waiting statement
        and the backend holding the lock are printed into the job log while the shard is stuck.
        """
        job = self.jobs()["postgres-suite"]
        self.assertIn("ALTER SYSTEM SET log_lock_waits = on", job,
                      "the postgres suite runs without logging a lock wait")
        self.assertIn("deadlock_timeout = '1s'", job,
                      "the postgres suite leaves deadlock_timeout at its default minute")
        self.assertIn("pg_reload_conf()", job, "the setting is written but never reloaded")

    def test_the_compose_job_reads_the_https_profile_too(self):
        """`docker compose config -q` without the profile never reads the caddy service.

        The https profile is the only part of docker-compose.yml with no automated read at all: a profile that
        stopped interpolating, or a Caddyfile that stopped parsing, passed every check and failed at the first
        pharmacy that put a domain in front of the stack. The job that already has Docker and the CI .env now
        interpolates the profile and has Caddy itself parse the file it would serve. A certificate is out of
        reach in CI (no DNS for the placeholder DOMAIN), and the comment in the step says so.
        """
        job = self.jobs()["compose-smoke"]
        self.assertIn("docker compose --profile https config -q", job,
                      "the compose job validates the default profile only, so the caddy service is never read")
        self.assertIn("caddy validate", job, "the Caddyfile is never parsed by Caddy")
        self.assertIn("deploy/Caddyfile", job, "the Caddyfile Caddy parses is not the one in the repository")

    # The only job allowed to narrow itself to an event: the nightly reporter runs after the matrix on the
    # scheduled run, and has nothing to do on a pull request or a merge.
    NIGHTLY_ONLY_JOBS = {"nightly-report"}

    def test_every_job_stamps_the_runner_it_got(self):
        """A job that hangs must still name the runner that took it.

        On 2026-12-06 two runs sat for two hours with their jobs marked in_progress on an assigned runner while
        every log blob answered 404, and nothing in the logs said which runner had them. timeout-minutes does not
        save you there: the runner is gone, so nothing enforces the bound. The first step of every job now prints
        the runner, the job and the UTC start time, so the next hang is visible from the logs themselves.
        """
        for name, job in self.jobs().items():
            self.assertRegex(
                job,
                r"(?m)^    steps:\n +- name: Runner\n +run: .*RUNNER_NAME.*",
                f"CI job '{name}' does not stamp the runner it got as its first step",
            )
    # Main-only jobs: a pull request carries 18 jobs instead of 27, and these are the ones it does not carry.
    # They still run on every push to main and nightly, and ci.yml's header names each of them with its reason.
    # No required check may appear here: a required context that never runs on a pull request can never be
    # satisfied there.
    MAIN_ONLY_JOBS = {
        "backend-313": "the shipped interpreter's full suite runs on main and nightly",
        "postgres-api-soak": "the POS load soak runs on main and nightly",
    }

    def test_the_py313_suite_reports_itself_and_nothing_waits_on_a_summary_job(self):
        """A summary job that only starts after its shards finish always enters at the back of the queue.

        On 2026-12-06 three main heads could not finish for 36 to 64 minutes with every shard green: their
        only remaining jobs were the backend fan-ins, queued with no runner, because a fan-in is created
        after its shards end and the queue was twenty runs deep. The required py3.12 fan-in stays - it is
        the context branch protection knows. The py3.13 fan-in went: it is not required, its three shards
        report their own results, and it was half of that tail.
        """
        jobs = self.jobs()
        self.assertNotIn("backend-py313", jobs, "the py3.13 fan-in is back, and it can only starve")
        for name, job in jobs.items():
            self.assertNotIn(
                "name: backend (py3.13)",
                job,
                f"'{name}' reports a py3.13 summary check, which is not a required context",
            )
        self.assertNotIn("backend (py3.13)", self.REQUIRED_CHECKS)
        self.assertIn("backend-313", jobs, "the py3.13 shards themselves must still run on main")
        self.assertIn("backend (py3.12)", self.REQUIRED_CHECKS,
                      "the required py3.12 summary must stay: branch protection knows that name")

    def test_every_ci_job_runs_on_a_pull_request_and_on_a_push_to_main(self):
        """Main's push has to run the same jobs a PR runs, or "main is green" means nothing.

        A job that names an event in its own `if:` silently narrows the set. It is worse than it looks:
        the condition is evaluated before the matrix expands, so the job reports a single skipped check
        under its unexpanded name and the required context "backend (py3.12)" never appears on that
        commit. Main could then read green on a commit where the required checks never ran.
        """
        head = CI.split("\njobs:", 1)[0]
        self.assertIn("pull_request:", head)
        self.assertRegex(head, r"push:\s*\n\s*branches:\s*\[main\]")
        self.assertRegex(
            head,
            r'schedule:\s*\n\s*- cron: "0 0 \* \* \*"',
            "the nightly full matrix on main is missing, or is not at 00:00 UTC (02:00 Cairo)",
        )
        jobs = self.jobs()
        for required in self.REQUIRED_CHECKS:
            self.job_for_check(required)
        for name, job in jobs.items():
            condition = re.search(r"(?m)^    if:\s*(.+)$", job)
            if name in self.NIGHTLY_ONLY_JOBS:
                self.assertIsNotNone(condition, f"'{name}' should run only on the schedule")
                self.assertIn("github.event_name == 'schedule'", condition.group(1))
                continue
            if name == "superseded":
                self.assertIsNotNone(condition, "the superseded job has no condition, so it runs every time")
                self.assertIn("needs.tip-guard.outputs.is_tip != 'true'", condition.group(1))
                continue
            if name in self.MAIN_ONLY_JOBS:
                self.assertIsNotNone(condition, f"'{name}' is listed as main-only but has no condition")
                self.assertIn(
                    "github.event_name != 'pull_request'",
                    condition.group(1),
                    f"'{name}' is main-only but its condition is {condition.group(1)!r}",
                )
                self.assertIn(
                    name,
                    CI.split("\njobs:", 1)[0],
                    f"'{name}' is main-only and ci.yml's header does not say so",
                )
                continue
            if condition is None:
                continue
            self.assertIn(
                self.TIP_GATE,
                condition.group(1),
                f"CI job '{name}' narrows itself ({condition.group(1)}) without checking the tip guard",
            )
            self.assertIn("tip-guard", job, f"CI job '{name}' gates on the tip guard without depending on it")
            if condition.group(1) == self.TIP_GATE:
                continue
            if condition.group(1) == "always() && " + self.TIP_GATE:
                self.assertEqual(name, "backend-py312", "only the required py3.12 fan-in may run with always()")
                continue
            self.assertIsNotNone(
                self.PATH_GATE.fullmatch(condition.group(1)),
                f"CI job '{name}' narrows itself ({condition.group(1)}); the allowed shapes are the tip guard, the "
                "tip guard plus a path gate, and always() on the required fan-in",
            )
            self.assertIn(
                "needs.changes.outputs.run_all == 'true'",
                condition.group(1),
                f"CI job '{name}' gates on a path without failing open: an unclassified change would skip it",
            )
            needs = re.search(r"(?m)^    needs: \[(.*)\]$", job)
            self.assertIsNotNone(needs, f"CI job '{name}' gates on a path but depends on nothing")
            self.assertIn("changes", needs.group(1), f"CI job '{name}' gates on a path without depending on 'changes'")

    def test_a_superseded_main_push_skips_its_jobs_instead_of_taking_runners(self):
        """A queued run for a head that is no longer main must not take the full matrix.

        The per-commit concurrency group means a queued push run is never cancelled by the next merge, which is
        what keeps every commit's checks honest. The cost is a queue full of runs for heads nobody will ship: on
        2026-12-06, 13 of 26 queued runs were for heads that were no longer the tip, about 364 queued jobs on trees
        that would never be released. The tip guard answers from the live remote in seconds and every job that takes
        a runner is gated on it, so a superseded run reports its work as skipped, not as a green build.
        """
        jobs = self.jobs()
        guard = jobs["tip-guard"]
        self.assertRegex(guard, r"(?m)^    outputs:\n      is_tip: \$\{\{ steps\.\w+\.outputs\.is_tip \}\}$")
        self.assertIn("backend/scripts/ci_tip_guard.py", guard, "the guard job runs no guard")
        self.assertIn('--sha "$GITHUB_SHA"', guard, "the guard does not compare the commit this run is building")
        self.assertIn('--event "$GITHUB_EVENT_NAME"', guard, "the guard cannot tell a push from a pull request")
        self.assertIn("ls-remote", GUARD_SCRIPT, "the guard does not read the live remote")
        self.assertNotIn("origin/main", GUARD_SCRIPT, "the guard compares against the checkout it is building")

        ungated = {"tip-guard", "superseded", "nightly-report", "backend-py312"}
        for name, job in jobs.items():
            if "runs-on:" not in job or name in ungated:
                continue
            self.assertIn(self.TIP_GATE, job, f"CI job '{name}' takes a runner without checking the tip")
            needs = re.search(r"(?m)^    needs: \[(.*)\]$", job)
            self.assertIsNotNone(needs, f"CI job '{name}' gates on the tip guard but depends on nothing")
            self.assertIn("tip-guard", needs.group(1),
                          f"CI job '{name}' gates on the tip guard but does not depend on it")
        # The fan-in needs no condition of its own: a skipped shard skips the job that needs it. There is only one
        # fan-in left - the required py3.12 name - because the py3.13 summary job was removed (see
        # test_the_py313_suite_reports_itself_and_nothing_waits_on_a_summary_job); its shards still run on main.
        self.assertIn("backend-312", jobs["backend-py312"], "'backend-py312' is no longer a fan-in over backend-312")
        self.assertNotIn("backend-py313", jobs, "the py3.13 fan-in is back, and it can only starve")
        self.assertIn("backend-313", jobs, "the py3.13 shards themselves must still run on main")

        superseded = jobs["superseded"]
        self.assertIn("SUPERSEDED", superseded, "a superseded run has nothing in it that says so")
        self.assertIn("GITHUB_STEP_SUMMARY", superseded, "a superseded run writes no summary")

    def test_every_required_check_is_backed_by_real_work(self):
        """A required check that runs nothing is worse than a missing one: it reports green about nothing.

        A fan-in job is allowed only when the jobs it needs actually run the suite, and a required check
        with no `needs` must run pytest itself.
        """
        jobs = self.jobs()
        for name in self.REQUIRED_CHECKS:
            job = self.job_for_check(name)
            need = re.search(r"(?m)^    needs:\s*(\[.*\])\s*$", job)
            if need is None:
                # Not a fan-in: the check is the job's own work (a build, a typecheck, a test run).
                self.assertRegex(job, r"(?m)^\s+(?:- )?run: ", f"required check '{name}' runs nothing")
                continue
            deps = re.findall(r"[\w.-]+", need.group(1))
            self.assertTrue(deps, f"required check '{name}' has an empty needs list")
            # The tip guard decides whether this run does its work at all, and `changes` decides which paths it has
            # to cover. Neither is a test job, so neither is what a fan-in is checked against; a check that depends
            # on them still has to fan in over the suite.
            deps = [dep for dep in deps if dep not in ("tip-guard", "changes")]
            if not deps:
                self.assertRegex(job, r"(?m)^\s+(?:- )?run: ", f"required check '{name}' runs nothing")
                continue
            for dep in deps:
                self.assertIn(dep, jobs, f"'{name}' needs unknown job '{dep}'")
                self.assertIn("pytest", jobs[dep], f"'{name}' fans in over '{dep}', which runs no tests")

    def test_each_suite_is_sharded_and_every_shard_selects_its_own_share(self):
        """Shards partition the file list by the file name's checksum: the modulus must equal the shard count, or a
        shard would run a subset twice or not at all, and the union would stop being the whole suite. The key is the
        name, not the file's position in the list, so adding one test file cannot move another file's shard."""
        jobs = self.jobs()
        for job_id, count in (("backend-312", 4), ("backend-313", 3)):
            self.assertIn(job_id, jobs, f"suite shard job '{job_id}' is missing from ci.yml")
            job = jobs[job_id]
            self.assertIn("shard: [%s]" % ", ".join(str(i) for i in range(1, count + 1)), job)
            self.assertIn("cksum", job, f"'{job_id}' does not key the shard on the file name")
            self.assertIn("h %% %d" % count, job, f"'{job_id}' does not split the file list {count} ways")
            self.assertIn("${{ matrix.shard }} %% %d" % count, job,
                          f"'{job_id}' does not compare against the shard number {count} ways")

    def test_the_postgres_suite_is_sharded_wider_on_main_than_on_a_pull_request(self):
        """Both widths must stay a partition of the whole suite: the modulus is the job total, not a literal.

        Four shards on a pull request and eight on main: the union is every test file either way, and no file
        runs twice.
        """
        job = self.jobs()["postgres-suite"]
        self.assertIn("fromJSON('[1, 2, 3, 4]')", job, "the pull request lane is not four postgres shards")
        self.assertIn("fromJSON('[1, 2, 3, 4, 5, 6, 7, 8]')", job, "main is not eight postgres shards")
        self.assertIn("github.event_name == 'pull_request'", job)
        self.assertIn("cksum", job, "the postgres shard is not keyed on the file name")
        self.assertIn("h % ${{ strategy.job-total }}", job,
                      "the shard modulus is not the job total, so a shard would not be a partition")
        self.assertIn("${{ matrix.shard }} % ${{ strategy.job-total }}", job,
                      "the shard number is not compared against the job total")
        self.assertIn("${{ strategy.job-total }}", job.split("name: postgres suite", 1)[1].split("\n", 1)[0],
                      "the check name does not carry the shard total, so a PR and a main run report the same name")

    def test_the_changes_job_answers_before_the_matrix_does(self):
        """The flags have to be known before any heavy job takes a runner, and they have to come from the diff.

        A job that guesses its own paths from `github.event` cannot tell a docs change from a sale change, and a job
        that reads the diff itself pays a checkout for every answer. One job answers, everyone else asks it.
        """
        job = self.jobs()["changes"]
        for flag in ("backend", "frontend", "desktop", "docker", "run_all"):
            self.assertIn(f"      {flag}: ${{{{ steps.paths.outputs.{flag} }}}}", job,
                          f"the changes job does not publish '{flag}'")
        self.assertIn("backend/scripts/ci_changed_paths.py", job, "the changes job runs no classifier")
        self.assertIn("fetch-depth: 0", job, "the classifier cannot see the base commit")

    def test_the_classifier_is_driven_by_tests(self):
        """A fail-open rule that nobody tests is a rule that quietly starts failing closed."""
        tests = (ROOT / "backend" / "tests" / "test_ci_changed_paths.py")
        self.assertTrue(tests.exists(), "the path classifier has no tests")
        body = tests.read_text()
        for case in ("run_all", "classify(", "push", "schedule"):
            self.assertIn(case, body, f"the classifier tests never exercise '{case}'")

    def test_the_required_py312_fan_in_cannot_be_green_on_a_skipped_shard(self):
        """A skipped job reports Success, so `needs` alone would let a red shard through as a green required check.

        The fan-in therefore runs with always() and asserts the shards' result itself: success passes, skipped means
        nothing backend changed, and anything else fails the required context.
        """
        job = self.jobs()["backend-py312"]
        self.assertIn("always()", job, "the fan-in relies on `needs` to skip it, which reports Success")
        self.assertIn("needs.backend-312.result", job, "the fan-in never looks at what the shards concluded")
        self.assertIn("exit 1", job, "the fan-in cannot fail, so a red shard would merge")

    def test_a_failing_nightly_opens_an_issue_and_a_passing_one_closes_it(self):
        """A red scheduled run is too quiet to be the only trace of a drift break on main."""
        job = self.jobs()["nightly-report"]
        self.assertRegex(job, r"(?m)^    if: .*github\.event_name == 'schedule'")
        self.assertRegex(job, r"(?m)^      issues: write")
        self.assertIn("ci-nightly", job)
        self.assertIn("gh issue create", job)
        self.assertIn("gh issue close", job)

    def test_the_nightly_workflow_files_an_issue_when_it_fails_and_closes_it_when_it_passes(self):
        """A red night is too quiet to be the only trace of it.

        The 2026-12-05 scheduled run failed the whole backend suite and nothing said so until the morning, so the
        night now opens an issue with the failing jobs, the commit and the run, and the first night that passes
        closes it again. It carries its own label: ci.yml's nightly-report closes every open issue labelled
        ci-nightly, and two workflows sharing one label would close each other's failure while it is still red.
        """
        body = NIGHTLY.split("\njobs:\n", 1)[1]
        blocks = dict(re.findall(r"(?m)^  ([A-Za-z][\w-]*):\n(.*?)(?=^  [A-Za-z][\w-]*:\n|\Z)", body, re.S))
        reporters = [text for text in blocks.values() if "gh issue create" in text]
        self.assertTrue(reporters, "nightly.yml has no job that files an issue when the night fails")
        job = reporters[0]
        self.assertRegex(job, r"(?m)^    if: .*always\(\)", "the reporter must run even when a job it needs failed")
        self.assertRegex(job, r"(?m)^      issues: write")
        self.assertIn("toJSON(needs)", job, "the issue must name the jobs that failed")
        self.assertIn("gh issue close", job, "a passing night has to close the issue it opened")
        labels = set(re.findall(r"--label ([A-Za-z0-9_.-]+)", job))
        self.assertTrue(labels, "the reporter names no label, so its issue cannot be found again")
        self.assertNotIn("ci-nightly", labels,
                         "the nightly workflow needs its own label, or ci.yml's reporter closes its issue")
        needs = re.search(r"(?m)^    needs:\s*(\[.*\])\s*$", job)
        self.assertIsNotNone(needs, "the reporter has to depend on the night's jobs, or it cannot see them fail")
        for dep in ("backend-full", "restore-drill", "dependency-audit"):
            self.assertIn(dep, needs.group(1), f"the nightly reporter does not watch '{dep}'")

    def test_a_push_to_main_gets_its_own_run_and_is_not_cancelled_by_the_next_merge(self):
        """The NEXT MERGE never cancels a push run: the group is keyed by the commit, so no commit is left without checks.

        Two merges in a row used to leave one commit with a cancelled, job-less run: no checks at all. This still
        asserts exactly that, and nothing more. It does not forbid the tip guard from cancelling a run it has
        decided is superseded (see CiTipGuardCancel): that is a decision about a head a newer head contains, made
        by the guard from the live remote, not GitHub's concurrency rule cancelling a queued run for the wrong
        reason. The old docstring called any cancel of a push run a failure, and a skipped matrix that finishes as
        success is the worse lie.
        """
        group = re.search(r"(?m)^  group:\s*(.+)$", CI).group(1)
        self.assertIn("github.sha", group,
                      "the concurrency group is per ref, so a queued push run is cancelled by the next merge")
        self.assertIn("github.event_name == 'push'", group)

    def test_a_running_staging_deploy_is_not_cancelled_by_the_next_merge(self):
        """Staging is the only proof that main builds and deploys, and a cancel is not a deploy.

        The group was static with cancel-in-progress: true, so every merge killed the deploy already in flight:
        at about thirty merges a day the chain never completed, and each cancelled run was recorded as a failed
        deployment. Serialised instead: the running deploy finishes, the newest head waits behind it as the one
        pending run, and a pending run for an older head is dropped before it starts, so nothing deploys a stale
        head and the last deploy to land is a completed one of the newest main.
        """
        group = re.search(r"(?m)^  group:\s*(.+)$", STAGING).group(1)
        self.assertNotIn("${{", group, "the staging group is per ref, so two deploys can run at once")
        self.assertRegex(STAGING, r"(?m)^  cancel-in-progress: false$",
                         "a running staging deploy is cancelled by the next merge, so the chain never completes")

    def test_a_superseded_staging_run_deploys_nothing(self):
        """Serialising the deploys let a queued deploy go stale: its head can stop being main while it waits.

        With one running and one pending run, the pending one holds the newest head when it is queued and can then
        wait twenty minutes for a runner. If main moves in that time, deploying it would put an old head on staging,
        which is the one thing serialising was meant to prevent. The same tip guard ci.yml uses gates the deploy, and
        it fails open: a guard that cannot prove the head is stale lets the deploy run.
        """
        guard = re.search(r"(?m)^  tip-guard:\n(.*?)(?=^  [a-z0-9-]+:\n|\Z)", STAGING, re.S)
        self.assertIsNotNone(guard, "staging has no tip guard, so a queued deploy can land an old head")
        self.assertIn("backend/scripts/ci_tip_guard.py", guard.group(1), "the staging guard is not the same guard")
        self.assertIn('--sha "$GITHUB_SHA"', guard.group(1))
        self.assertIn('--event "$GITHUB_EVENT_NAME"', guard.group(1),
                      "a manual run would be gated, and deploying a chosen ref on purpose is what a manual run is for")
        deploy = re.search(r"(?m)^  staging:\n(.*?)(?=^  [a-z0-9-]+:\n|\Z)", STAGING, re.S).group(1)
        self.assertIn("needs: [tip-guard]", deploy, "the deploy does not wait for the guard")
        self.assertIn("needs.tip-guard.outputs.is_tip == 'true'", deploy,
                      "the deploy runs without checking whether its head is still main")
        superseded = re.search(r"(?m)^  superseded:\n(.*?)(?=^  [a-z0-9-]+:\n|\Z)", STAGING, re.S)
        self.assertIsNotNone(superseded, "a skipped deploy and a deploy that never ran would look the same")
        self.assertIn("nothing was deployed", superseded.group(1), "the skipped deploy says nothing")

    def test_the_workflow_says_which_checks_are_deliberately_not_on_main(self):
        head = CI.split("\njobs:", 1)[0]
        self.assertIn("Deliberately NOT on a push to main", head)
        for workflow in ("codeql.yml", "image-scan.yml", "stuck-run-watchdog.yml"):
            self.assertIn(workflow, head)

    def test_a_suite_shard_streams_its_output_and_bounds_each_test(self):
        """A shard that hangs has to be diagnosable from its own log while it hangs.

        The postgres shard used to run pytest with its output redirected into /tmp/pg_shard.log and tail
        that file afterwards, so a shard stuck in a test showed an empty job log, and the tail never ran
        because the job was killed first. The step now streams its output and each test carries a timeout,
        so a hang names itself instead of spending the job's 30 minutes in silence.
        """
        job = self.jobs()["postgres-suite"]
        self.assertIn("PYTHONUNBUFFERED=1", job, "the shard's output is buffered, so a hang prints nothing")
        self.assertNotIn("| tee", job, "a pipe through tee block-buffers, so the runner sees the suite in bursts")
        self.assertNotRegex(
            job, r"pytest[^\n]*>\s*/tmp/",
            "pytest output is redirected into a file, so a hang shows nothing while it hangs",
        )
        self.assertRegex(job, r"--timeout=\d+", "the shard has no per-test timeout, so a hang eats the job timeout")
        self.assertIn("pytest-timeout", (ROOT / "backend" / "requirements-dev.txt").read_text(),
                      "the shard passes --timeout without installing pytest-timeout")

    def test_a_stalled_postgres_shard_costs_minutes_not_half_an_hour(self):
        """A healthy shard runs in 574 to 1012 seconds (measured 2026-12-10); a stalled one used to hold a runner
        for 30 minutes.

        The wall has to contain both stall-dump snapshots at seven and fourteen minutes, and the slowest measured
        shard plus its setup: on 2026-12-10 the four shards took 574.14s, 609.49s, 711.31s and 1011.70s of pytest
        on the same image with the same tests, and the heaviest (shard 1, 1524 tests) swung from 660.43s to
        1011.70s within an hour. That range is the runner, not the suite, so the wall follows the range: 25
        minutes, which is the slow end plus setup and still under the hard ceiling this guard enforces - half an
        hour, 30 minutes. A shard that reaches 25 minutes is a shard-split problem, not a number to raise again.
        """
        job = self.jobs()["postgres-suite"]
        limit = int(re.search(r"(?m)^    timeout-minutes: (\d+)$", job).group(1))
        self.assertGreaterEqual(limit, 10, "the wall leaves no headroom over a 574-1012s shard")
        self.assertLessEqual(limit, 25, "a stalled shard holds a runner far longer than its dumps need")
        self.assertLess(limit, 30, "half an hour is the ceiling: past it a stall costs what the wall was made to stop")

    def test_lint_runs_the_configured_ruff_rules(self):
        # pyproject.toml selects the rules; a configured linter that never runs catches nothing.
        self.assertRegex(CI, r"ruff==\d+\.\d+\.\d+")
        self.assertIn("ruff check", CI)


class CodeQlWorkflow(unittest.TestCase):
    """Code scanning follows the merge, scoped to the paths it changed; a pull request no longer pays for it."""

    def test_codeql_runs_on_a_merge(self):
        """Not a required context, so on a pull request it only reported after the merge was decided."""
        on_block = CODEQL.split("\njobs:", 1)[0]
        self.assertRegex(on_block, r"(?m)^  push:\n\s+branches: \[main\]$")

    def test_codeql_does_not_run_on_a_pull_request(self):
        """334 pull-request runs a day for a check that never held a merge; the merge scan replaces them."""
        on_block = CODEQL.split("\njobs:", 1)[0]
        self.assertNotRegex(on_block, r"(?m)^  pull_request:")

    def test_codeql_scans_the_whole_tree_on_a_schedule(self):
        on_block = CODEQL.split("\njobs:", 1)[0]
        self.assertIn('"0 0 * * *"', on_block, "the nightly whole-tree scan is missing")
        self.assertIn('"0 6 * * 1"', on_block, "the weekly scan is missing")

    def test_a_path_no_glob_recognises_scans_every_language(self):
        """Fail open: a workflow or a helper script is exactly where a supply-chain change hides.

        A run may only skip when every changed path is documentation or belongs to a language another run
        analyses. Anything else scans every language.
        """
        self.assertIn('BENIGN:', CODEQL)
        self.assertIn('unrecognised=$(printf', CODEQL)

    def test_the_fail_open_union_covers_every_language_glob(self):
        union = re.search(r"(?m)^\s+UNION: '(.+)'$", CODEQL).group(1)
        globs = re.findall(r"(?m)^\s+paths: (\S+)$", CODEQL)
        self.assertTrue(globs, "the matrix declares no language globs")
        for glob in globs:
            self.assertIn(glob, union, "a language glob the union does not list would be read as unknown")

    def test_each_language_is_scoped_to_the_paths_it_analyses(self):
        self.assertIn("^backend/", CODEQL)
        self.assertIn("^(frontend|desktop)/", CODEQL)
        self.assertIn("steps.scope.outputs.scan == 'true'", CODEQL)


class WebServerHeaders(unittest.TestCase):
    """Static responses get the security headers; /api/ responses keep the API's own, not a second set."""

    SECURITY_HEADERS = ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy")

    def locations(self) -> dict[str, str]:
        blocks = re.findall(r"(?m)^\s*location\s+(\S+)\s*\{([^}]*)\}", NGINX)
        self.assertTrue(blocks, "could not parse location blocks out of nginx.conf")
        return {path.strip(): body for path, body in blocks}

    def test_static_locations_send_the_security_headers(self):
        # nginx does not inherit add_header into a location that sets its own, so each block repeats them.
        for path, body in self.locations().items():
            if path == "/api/":
                continue
            for header in self.SECURITY_HEADERS:
                self.assertIn(header, body, f"location {path} is missing {header}")

    def test_the_api_location_does_not_add_its_own_security_headers(self):
        # The API sets nosniff / DENY / same-origin itself; a second set here would send two values.
        api = self.locations()["/api/"]
        for header in self.SECURITY_HEADERS:
            self.assertNotIn(header, api, f"/api/ must not add {header}: the API already sets it")

    def test_the_nginx_version_is_not_announced(self):
        # Server header and error pages would otherwise say "nginx/1.30.x": a free hint for anyone looking for a known bug.
        self.assertRegex(NGINX, r"(?m)^\s*server_tokens\s+off\s*;")
    def test_static_locations_send_a_report_only_content_security_policy(self):
        # Report-only first: the browser logs what a policy WOULD block, nothing is blocked. Checked against the built SPA
        # in a real browser (28 pages, 0 violations); enforce it once a pilot pharmacy has run a few weeks without reports.
        for path, body in self.locations().items():
            if path == "/api/":
                continue
            self.assertIn("Content-Security-Policy-Report-Only", body, f"location {path} is missing the report-only CSP")
            for part in ("default-src 'self'", "script-src 'self'", "object-src 'none'", "frame-ancestors 'none'"):
                self.assertIn(part, body, f"location {path}: CSP lacks {part}")
            self.assertNotIn("unsafe-eval", body)
            self.assertNotRegex(body, r"script-src[^;]*unsafe-inline")

    def test_values_match_the_api_middleware(self):
        main_py = (ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn('"X-Frame-Options", "DENY"', main_py)
        self.assertIn('"Referrer-Policy", "same-origin"', main_py)
        self.assertIn("X-Frame-Options DENY", NGINX)
        self.assertIn("Referrer-Policy same-origin", NGINX)

    def test_https_profile_sends_hsts(self):
        self.assertRegex(CADDY, r'Strict-Transport-Security\s+"max-age=\d+"')


class ProductionGate(unittest.TestCase):
    """The only job that runs production mode has to do more than render and log in.

    QA read the production path (issue #1539): the smoke was read-only, so a stack where every write answered
    500 passed every gate, the strict config guard was off in every CI run of the stack, and the job was not a
    required check. These tests keep the three of them from quietly going back.
    """

    def test_compose_smoke_boots_with_the_production_guard_on(self):
        job = CI.split("\n  compose-smoke:\n", 1)[1].split("\n  nightly-report:", 1)[0]
        self.assertIn("PHARMACORE_STRICT_CONFIG=1", job,
                      "compose-smoke boots with the strict guard off, so production boots with a guard CI never runs")
        self.assertNotIn("PHARMACORE_STRICT_CONFIG=0", job)
        self.assertIn("PHARMACORE_DEMO_DATA=0", job, "compose-smoke must not seed demo accounts")

    def test_compose_smoke_runs_the_write_day_and_the_upgrade_check(self):
        job = CI.split("\n  compose-smoke:\n", 1)[1].split("\n  nightly-report:", 1)[0]
        self.assertIn("./deploy/smoke.sh", job)
        self.assertIn("app.modules.platform.safe_upgrade", job,
                      "compose-smoke never checks the schema is where the app left it after writing to it")
        self.assertIn('grep -q "Already up to date"', job)

    def test_the_smoke_runs_the_write_day(self):
        smoke = (ROOT / "deploy" / "smoke.sh").read_text(encoding="utf-8")
        self.assertIn("write_day.py", smoke, "the deploy smoke is read-only: a stack where every write answers 500 passes it")
        self.assertIn("SMOKE_WRITE_DAY", smoke, "a live pharmacy needs a documented way to skip the write day")
        write_day = ROOT / "deploy" / "write_day.py"
        self.assertTrue(write_day.is_file(), "deploy/smoke.sh names a write day script that does not exist")
        source = write_day.read_text(encoding="utf-8")
        for path in ("/api/shifts/open", "/api/sales", "/returns", "/api/purchases", "/receive",
                     "/api/finance/daily-closing", "/export", "/api/ledger/trial-balance", "/close"):
            self.assertIn(path, source, f"the write day never exercises {path}")

    def test_staging_runs_the_production_guard_too(self):
        self.assertIn("PHARMACORE_STRICT_CONFIG=1", STAGING)
        self.assertNotIn("PHARMACORE_STRICT_CONFIG=0", STAGING)

    def test_the_startup_line_reads_the_same_demo_flag_the_seeding_reads(self):
        main_py = (ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertNotIn('os.getenv("PHARMACORE_DEMO_DATA", "1")', main_py,
                         "the startup log line has its own default for demo data, so it can tell an operator demo "
                         "accounts are on while seeding has them off")
        starting = main_py.split('"PharmaCore starting:', 1)[1][:600]
        self.assertIn("_demo_enabled()", starting)


class ShellScripts(unittest.TestCase):
    """The one-command gates and the deploy smoke script must at least parse: neither runs in CI."""

    def test_scripts_parse(self):
        if shutil.which("bash") is None:
            self.skipTest("bash not installed on this host")
        for script in ("scripts/verify.sh", "deploy/smoke.sh"):
            result = subprocess.run(["bash", "-n", str(ROOT / script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, f"{script} does not parse: {result.stderr.strip()}")

    def run_verify(self, stub_exit: int) -> subprocess.CompletedProcess:
        """Run scripts/verify.sh with stub python/npx/npm/node binaries, so only the runner itself is exercised."""
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("python", "npx", "npm", "node"):
                stub = Path(tmp) / name
                stub.write_text(f"#!/bin/sh\nexit {stub_exit}\n")
                stub.chmod(0o755)
            env = {"PATH": f"{tmp}:/usr/bin:/bin", "HOME": tmp}
            return subprocess.run(["bash", str(ROOT / "scripts" / "verify.sh"), "--skip-e2e"],
                                  capture_output=True, text=True, env=env, timeout=120)

    def test_verify_exits_zero_only_when_every_gate_passed(self):
        if shutil.which("bash") is None:
            self.skipTest("bash not installed on this host")
        ok = self.run_verify(0)
        self.assertIn("ALL GATES PASSED", ok.stdout)
        self.assertEqual(ok.returncode, 0, ok.stdout[-800:] + ok.stderr[-800:])
        bad = self.run_verify(1)
        self.assertIn("SOME GATES FAILED", bad.stdout)
        self.assertEqual(bad.returncode, 1, "a failing gate must make the script exit non-zero")
        self.assertIn("FAIL", bad.stdout)

    def test_verify_lists_every_gate_in_its_summary(self):
        # A gate that is defined but never run, or a name that never reaches the summary, is invisible.
        script = (ROOT / "scripts" / "verify.sh").read_text(encoding="utf-8")
        gates = re.findall(r'(?m)^\s*gate "([^"]+)"', script)
        self.assertGreaterEqual(len(gates), 6, f"expected the documented gates, found {gates}")
        self.assertIn("verify summary", script)
        self.assertIn("ALL GATES PASSED", script)

    # --- the nightly reporter's npm-advisory path ---------------------------------------------
    def _nightly_jobs(self) -> dict:
        body = NIGHTLY.split("\njobs:\n", 1)[1]
        blocks = re.findall(r"(?m)^  ([A-Za-z][\w-]*):\n(.*?)(?=^  [A-Za-z][\w-]*:\n|\Z)", body, re.S)
        self.assertTrue(blocks, "could not parse jobs out of nightly.yml")
        return {name: text for name, text in blocks}

    def _reporter_script(self) -> str:
        """The reporter step's own shell, dedented, so a test can run it exactly as the runner does."""
        step = self._nightly_jobs()["nightly-report"]
        match = re.search(r"(?m)^( +)run: \|\n((?:\1  .*\n)+)", step)
        self.assertIsNotNone(match, "the nightly reporter has no run script")
        indent = len(match.group(1)) + 2
        return "".join(line[indent:] + "\n" for line in match.group(2).splitlines())

    def _run_reporter(self, results: dict, npm_desktop: str = "", npm_frontend: str = "") -> list[str]:
        """Run the reporter with a stub gh that records its calls, and return the recorded calls."""
        import json as _json
        import os
        tmp = Path(tempfile.mkdtemp(prefix="nightly_report_"))
        self.addCleanup(shutil.rmtree, tmp, True)
        script = tmp / "report.sh"
        script.write_text(self._reporter_script())
        log = tmp / "gh.log"
        log.write_text("")
        gh = tmp / "gh"
        # one recorded line per call: the issue body carries newlines, so they are flattened for the assertions
        gh.write_text('#!/bin/sh\nprintf "gh %s\\n" "$*" | tr "\\n" "|" >> "$GH_LOG"\n'
                      'if [ "$1" = "issue" ] && [ "$2" = "list" ]; then echo 42; fi\nexit 0\n')
        gh.chmod(0o755)
        env = dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}", GH_LOG=str(log), GH_TOKEN="x",
                   GH_REPO="owner/repo", RUN_URL="https://example.invalid/run/1", SHA="abc123",
                   RESULTS=_json.dumps(results), NPM_DESKTOP=npm_desktop, NPM_FRONTEND=npm_frontend)
        subprocess.run(["bash", str(script)], env=env, check=True, capture_output=True, text=True)
        return [line for line in log.read_text().splitlines() if line.strip()]

    def test_an_npm_advisory_opens_the_issue_even_though_its_step_is_report_only(self):
        """npm audit runs with continue-on-error, so its job result is always success.

        The first version of this reporter watched the dependency-audit job, so an npm advisory filed nothing at
        all while the issue body claimed the dependency audit was covered. Each npm step now writes a marker and
        the reporter files on the marker; this runs the reporter's own script to prove an advisory with every job
        green still opens the issue, and that the body names what actually failed.
        """
        audit = self._nightly_jobs()["dependency-audit"]
        for step_id in ("npm_audit_desktop", "npm_audit_frontend"):
            self.assertIn(f"id: {step_id}", audit, f"{step_id} needs an id for its marker to reach the reporter")
            self.assertRegex(audit, r"(?s)" + step_id + r".*?GITHUB_OUTPUT",
                             f"{step_id} never writes its advisory marker")
        self.assertRegex(audit, r"(?s)continue-on-error: true.*?GITHUB_OUTPUT",
                         "npm audit must stay report-only: the marker, not a failed step, is what files the issue")
        self.assertIn("npm_desktop: ${{ steps.npm_audit_desktop.outputs.advisory }}", audit)
        self.assertIn("npm_frontend: ${{ steps.npm_audit_frontend.outputs.advisory }}", audit)
        reporter = self._nightly_jobs()["nightly-report"]
        self.assertIn("needs.dependency-audit.outputs.npm_desktop", reporter,
                      "the reporter reads the job result, not the npm marker")
        self.assertIn("needs.dependency-audit.outputs.npm_frontend", reporter)

        all_green = {job: {"result": "success"} for job in ("backend-full", "restore-drill", "dependency-audit")}
        calls = self._run_reporter(all_green, npm_desktop="true")
        creates = [c for c in calls if "issue create" in c]
        self.assertEqual(len(creates), 1, f"an npm advisory with every job green filed no issue: {calls}")
        self.assertIn("npm audit (desktop) found advisories", creates[0],
                      "the issue body has to name the ecosystem that failed")
        self.assertIn("What failed:", creates[0])

        calls = self._run_reporter(all_green, npm_desktop="true", npm_frontend="true")
        creates = [c for c in calls if "issue create" in c]
        self.assertEqual(len(creates), 1)
        self.assertIn("npm audit (desktop) found advisories", creates[0])
        self.assertIn("npm audit (frontend) found advisories", creates[0])

        calls = self._run_reporter(all_green)
        self.assertFalse([c for c in calls if "issue create" in c],
                         f"a clean night with no markers filed an issue: {calls}")
        self.assertTrue([c for c in calls if "issue close" in c],
                        "a clean night has to close the issue an earlier night opened")

        calls = self._run_reporter(dict(all_green, **{"backend-full": {"result": "failure"}}))
        creates = [c for c in calls if "issue create" in c]
        self.assertEqual(len(creates), 1)
        self.assertIn("backend-full (failure)", creates[0])


class CiTipGuard(unittest.TestCase):
    """The tip guard fails open: anything it cannot establish means "run the full suite"."""

    SCRIPT = ROOT / "backend" / "scripts" / "ci_tip_guard.py"
    TIP = "a" * 40
    OLD = "b" * 40

    def run_guard(self, git_output, sha=TIP, event="push", git_exit=0):
        """Run the guard with a stub `git` that prints `git_output`; return (outputs, summary)."""
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            stub = bindir / "git"
            stub.write_text("#!/bin/sh\ncat <<'OUT'\n%s\nOUT\nexit %d\n" % (git_output, git_exit))
            stub.chmod(0o755)
            out, summary = Path(tmp) / "out", Path(tmp) / "summary"
            out.write_text("")
            summary.write_text("")
            env = {**os.environ, "PATH": "%s:%s" % (bindir, os.environ["PATH"]),
                   "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary)}
            env.pop("GITHUB_ACTIONS", None)
            proc = subprocess.run([sys.executable, str(self.SCRIPT), "--repo", "owner/repo", "--branch", "main",
                                   "--sha", sha, "--event", event],
                                  capture_output=True, text=True, env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return out.read_text(), summary.read_text()

    def test_the_tip_runs_the_suite_and_a_superseded_head_skips_it(self):
        outputs, summary = self.run_guard("%s\trefs/heads/main" % self.TIP)
        self.assertIn("is_tip=true", outputs)
        self.assertIn("is the tip", summary)
        outputs, summary = self.run_guard("%s\trefs/heads/main" % self.OLD)
        self.assertIn("is_tip=false", outputs, "a superseded head would take the full matrix")
        self.assertIn("SUPERSEDED", summary, "a superseded head says nothing in its summary")

    def test_a_failed_fetch_runs_the_suite(self):
        outputs, _ = self.run_guard("fatal: unable to access the repository", git_exit=128)
        self.assertIn("is_tip=true", outputs, "a failed fetch skipped the suite instead of running it")

    def test_a_missing_main_ref_runs_the_suite(self):
        outputs, _ = self.run_guard("")
        self.assertIn("is_tip=true", outputs, "a missing main ref skipped the suite")

    def test_an_unparsable_answer_runs_the_suite(self):
        answers = (
            "fatal: could not read from remote repository",
            "not-a-sha\trefs/heads/main",
            "%s\trefs/heads/main" % ("a" * 39),
            "%s\trefs/heads/main\n%s\trefs/heads/main" % (self.TIP, self.OLD),
        )
        for answer in answers:
            outputs, _ = self.run_guard(answer)
            self.assertIn("is_tip=true", outputs, "an unparsable answer (%r) skipped the suite" % answer[:40])

    def test_a_head_that_is_not_a_sha_runs_the_suite(self):
        outputs, _ = self.run_guard("%s\trefs/heads/main" % self.TIP, sha="deadbeef")
        self.assertIn("is_tip=true", outputs, "an unparsable run head skipped the suite")

    def test_a_pull_request_or_a_scheduled_run_is_never_gated(self):
        for event in ("pull_request", "schedule"):
            outputs, _ = self.run_guard("%s\trefs/heads/main" % self.OLD, event=event)
            self.assertIn("is_tip=true", outputs, "a %s run was gated on the tip of main" % event)


class CiTipGuardCancel(unittest.TestCase):
    """A superseded head ends cancelled; a tip head runs everything; a failed cancel falls back to the skip."""

    SCRIPT = ROOT / "backend" / "scripts" / "ci_tip_guard.py"
    TIP = "a" * 40
    OLD = "b" * 40

    def run_guard(self, remote_tip, token="tok", api_status=202, then=None):
        """Run the guard with a stub git and a fake GitHub API. Returns (outputs, summary, calls)."""
        import http.server
        import threading
        calls = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                calls.append(self.path)
                self.send_response(api_status)
                self.end_headers()

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                bindir = Path(tmp) / "bin"
                bindir.mkdir()
                stub = bindir / "git"
                # The first look prints `remote_tip`; every later look prints `then` (default: the same answer).
                later = then or remote_tip
                stub.write_text("#!/bin/sh\nc=%s/count\nif [ -f $c ]; then echo '%s\trefs/heads/main'; "
                                "else touch $c; echo '%s\trefs/heads/main'; fi\n" % (tmp, later, remote_tip))
                stub.chmod(0o755)
                out, summary = Path(tmp) / "out", Path(tmp) / "summary"
                out.write_text("")
                summary.write_text("")
                shim = Path(tmp) / "run.py"
                shim.write_text(
                    "import importlib.util,sys\n"
                    "spec=importlib.util.spec_from_file_location('g', %r)\n"
                    "m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                    "orig=m.cancel_run\n"
                    "m.cancel_run=lambda repo,run,tok,api=None,opener=None: orig(repo,run,tok,'http://127.0.0.1:%d')\n"
                    "sys.exit(m.main(sys.argv[1:]))\n" % (str(self.SCRIPT), server.server_port))
                env = {**os.environ, "PATH": "%s:%s" % (bindir, os.environ["PATH"]),
                       "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary)}
                env.pop("GITHUB_ACTIONS", None)
                env.pop("GITHUB_TOKEN", None)
                if token:
                    env["GITHUB_TOKEN"] = token
                proc = subprocess.run([sys.executable, str(shim), "--repo", "o/r", "--sha", self.TIP,
                                       "--cancel-run-id", "4242"], capture_output=True, text=True, env=env)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return out.read_text(), summary.read_text(), list(calls)
        finally:
            server.shutdown()
            server.server_close()

    def test_a_superseded_head_cancels_its_own_run(self):
        outputs, summary, calls = self.run_guard(self.OLD)
        self.assertIn("is_tip=false", outputs)
        self.assertEqual(calls, ["/repos/o/r/actions/runs/4242/cancel"], "a superseded run was not cancelled")
        self.assertIn("Cancelling this run", summary)

    def test_a_tip_head_runs_everything_and_cancels_nothing(self):
        outputs, summary, calls = self.run_guard(self.TIP)
        self.assertIn("is_tip=true", outputs)
        self.assertEqual(calls, [], "the tip head cancelled its own run")
        self.assertNotIn("Cancelling", summary)

    def test_the_second_check_must_agree_before_a_cancel(self):
        # First look: superseded. Second look, just before the cancel: the head is the tip after all.
        outputs, summary, calls = self.run_guard(self.OLD, then=self.TIP)
        self.assertIn("is_tip=false", outputs, "the first answer was lost")
        self.assertEqual(calls, [], "a run was cancelled although the second check disagreed")
        self.assertIn("SECOND tip check", summary, "the summary does not say which check saved the run")

    def test_a_failing_second_check_does_not_cancel(self):
        outputs, summary, calls = self.run_guard(self.OLD, then="not-a-sha")
        self.assertEqual(calls, [], "a run was cancelled on a second check that could not be read")
        self.assertIn("NOT CANCELLED", summary)

    def test_a_failed_cancel_falls_back_to_the_skip_and_says_so(self):
        for kwargs in ({"api_status": 403}, {"token": ""}):
            outputs, summary, _ = self.run_guard(self.OLD, **kwargs)
            self.assertIn("is_tip=false", outputs, "the fallback lost the superseded answer")
            self.assertIn("CANCEL FAILED", summary, "a failed cancel was not said in the summary (%r)" % kwargs)

    def test_the_guard_job_can_cancel_and_nothing_else_can(self):
        guard = CI.split("\n  tip-guard:", 1)[1].split("\n  superseded:", 1)[0]
        self.assertRegex(guard, r"(?m)^    permissions:\n      contents: read\n      actions: write")
        self.assertIn("--cancel-run-id", guard)
        self.assertEqual(len(re.findall(r"(?m)^\s+actions: write$", CI)), 1, "actions: write must be on the guard job alone")



if __name__ == "__main__":
    unittest.main()
