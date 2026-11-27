"""Deployment files stay consistent: the API image's pg client matches the database image, the API runs as a
non-root user with a healthcheck, data, backups and the database each have a named volume, and the CI workflow installs
what each job runs and stays bounded, and the web server sends one set of security headers."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "backend" / "Dockerfile").read_text()
COMPOSE = (ROOT / "docker-compose.yml").read_text()
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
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

    def test_lint_runs_the_configured_ruff_rules(self):
        # pyproject.toml selects the rules; a configured linter that never runs catches nothing.
        self.assertRegex(CI, r"ruff==\d+\.\d+\.\d+")
        self.assertIn("ruff check", CI)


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

    def test_values_match_the_api_middleware(self):
        main_py = (ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn('"X-Frame-Options", "DENY"', main_py)
        self.assertIn('"Referrer-Policy", "same-origin"', main_py)
        self.assertIn("X-Frame-Options DENY", NGINX)
        self.assertIn("Referrer-Policy same-origin", NGINX)

    def test_https_profile_sends_hsts(self):
        self.assertRegex(CADDY, r'Strict-Transport-Security\s+"max-age=\d+"')


if __name__ == "__main__":
    unittest.main()
