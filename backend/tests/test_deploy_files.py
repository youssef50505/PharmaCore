"""Deployment files stay consistent: the API image's pg client matches the database image, the API runs as a
non-root user with a healthcheck, data, backups and the database each have a named volume, and the CI workflow installs
what each job runs and stays bounded, and the web server sends one set of security headers."""
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "backend" / "Dockerfile").read_text()
COMPOSE = (ROOT / "docker-compose.yml").read_text()
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
CODEQL = (ROOT / ".github" / "workflows" / "codeql.yml").read_text()
NGINX = (ROOT / "frontend" / "nginx.conf").read_text()
CADDY = (ROOT / "deploy" / "Caddyfile").read_text()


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


class CiWorkflow(unittest.TestCase):
    """A job that runs pytest needs pytest installed, and no job may run unbounded."""

    def jobs(self) -> dict[str, str]:
        body = CI.split("\njobs:\n", 1)[1]
        blocks = re.findall(r"(?m)^  ([a-z][\w-]*):\n(.*?)(?=^  [a-z][\w-]*:\n|\Z)", body, re.S)
        self.assertTrue(blocks, "could not parse jobs out of ci.yml")
        return {name: text for name, text in blocks}

    def test_every_job_that_runs_pytest_installs_the_test_dependencies(self):
        for name, job in self.jobs().items():
            if "pytest" in job:
                self.assertIn("requirements-dev.txt", job,
                              f"CI job '{name}' runs pytest without installing backend/requirements-dev.txt")

    def test_every_job_is_bounded_and_the_token_is_read_only(self):
        self.assertRegex(CI, r"(?m)^permissions:\n\s+contents: read")
        for name, job in self.jobs().items():
            self.assertRegex(job, r"(?m)^    timeout-minutes: \d+", f"CI job '{name}' has no timeout-minutes")

    # The jobs a merge to main runs. They are the integration checks: the real database, the real
    # browser and the real compose stack against the merged tree. Everything else runs on the pull
    # request, where the change was reviewed and its diff tested, and on the nightly full matrix.
    MAIN_MERGE_SMOKE_JOBS = {
        "secret-scan",
        "migration-head",
        "dependency-audit",
        "postgres-smoke",
        "e2e",
        "compose-smoke",
        "desktop-resilience",
    }

    def test_ci_runs_the_full_matrix_on_a_pull_request_and_the_smoke_set_on_a_merge(self):
        """A merge to main runs the smoke set; the full matrix runs on the PR and nightly on main.

        The set is pinned so a new job cannot silently join the merge path (and start costing a full
        suite per merge again) or silently leave it (and stop being checked on main at all). A job that
        narrows itself with an event condition is exactly what this test exists to catch.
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
        merge_jobs = {
            name for name, job in jobs.items() if re.search(r"(?m)^    if:\s*(.+)$", job) is None
        }
        self.assertEqual(
            merge_jobs,
            self.MAIN_MERGE_SMOKE_JOBS,
            "the set of jobs that run on a merge to main changed; change this pinned set deliberately, "
            "with the cost of a full suite per merge in mind",
        )
        for name, job in jobs.items():
            condition = re.search(r"(?m)^    if:\s*(.+)$", job)
            if condition:
                self.assertTrue(
                    "github.event_name != 'push'" in condition.group(1)
                    or "github.event_name == 'schedule'" in condition.group(1),
                    f"CI job '{name}' narrows itself to an event this test does not know about: "
                    f"{condition.group(1)}",
                )

    def test_a_failing_nightly_opens_an_issue_and_a_passing_one_closes_it(self):
        """A red scheduled run is too quiet to be the only trace of a drift break on main."""
        job = self.jobs()["nightly-report"]
        self.assertRegex(job, r"(?m)^    if: .*github\.event_name == 'schedule'")
        self.assertRegex(job, r"(?m)^      issues: write")
        self.assertIn("ci-nightly", job)
        self.assertIn("gh issue create", job)
        self.assertIn("gh issue close", job)

    def test_a_push_to_main_gets_its_own_run_and_is_not_cancelled_by_the_next_merge(self):
        """Two merges in a row used to leave one commit with a cancelled, job-less run: no checks at all."""
        group = re.search(r"(?m)^  group:\s*(.+)$", CI).group(1)
        self.assertIn("github.sha", group,
                      "the concurrency group is per ref, so a queued push run is cancelled by the next merge")
        self.assertIn("github.event_name == 'push'", group)

    def test_the_workflow_says_which_checks_are_deliberately_not_on_main(self):
        head = CI.split("\njobs:", 1)[0]
        self.assertIn("Deliberately NOT on a push to main", head)
        for workflow in ("codeql.yml", "image-scan.yml"):
            self.assertIn(workflow, head)

    def test_lint_runs_the_configured_ruff_rules(self):
        # pyproject.toml selects the rules; a configured linter that never runs catches nothing.
        self.assertRegex(CI, r"ruff==\d+\.\d+\.\d+")
        self.assertIn("ruff check", CI)


class CodeQlWorkflow(unittest.TestCase):
    """Code scanning is narrowed to the paths that changed, and the merge no longer rescans the tree."""

    def test_codeql_does_not_run_on_a_merge(self):
        on_block = CODEQL.split("\njobs:", 1)[0]
        self.assertNotRegex(on_block, r"(?m)^  push:")

    def test_codeql_scans_the_whole_tree_on_a_schedule(self):
        on_block = CODEQL.split("\njobs:", 1)[0]
        self.assertIn('"0 0 * * *"', on_block, "the nightly whole-tree scan is missing")
        self.assertIn('"0 6 * * 1"', on_block, "the weekly scan is missing")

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


if __name__ == "__main__":
    unittest.main()
