"""Production deploy readiness of the Docker stack itself: SIGTERM must reach uvicorn (exec form),
the API container must get a long enough stop grace period for a backup tick to finish, the stack
must fail fast on unsafe settings (strict config on by default), and the upgrade doc must match the
Alembic reality (safe_upgrade), not the pre-Alembic note."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "backend" / "Dockerfile").read_text()
COMPOSE = (ROOT / "docker-compose.yml").read_text()
DOC = (ROOT / "docs" / "deployment-docker.md").read_text()
ENV_EXAMPLE = (ROOT / ".env.example").read_text()
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()


def _api_block() -> str:
    return COMPOSE.split("\n  api:")[1].split("\n  web:")[0]


class DeployProductionConfig(unittest.TestCase):
    def test_uvicorn_is_pid1_exec_form(self):
        # Shell form without exec makes the shell PID 1 and SIGTERM never reaches uvicorn
        # (docker stop then SIGKILLs after the grace period). Docker docs: use the exec form,
        # or exec inside the shell command when variable expansion is needed.
        cmd = re.search(r'(?m)^CMD \["sh", "-c", "([^"]+)"\]', DOCKERFILE)
        self.assertTrue(cmd, "backend Dockerfile CMD must stay a single sh -c line this test can read")
        self.assertIn("exec uvicorn", cmd.group(1), "uvicorn must replace the shell (exec) to receive SIGTERM")

    def test_api_stop_grace_period_covers_a_backup_tick(self):
        # Default grace is 10s; a pg_dump backup tick needs longer or docker stop SIGKILLs it mid-write.
        api = _api_block()
        m = re.search(r"stop_grace_period:\s*(\d+)s", api)
        self.assertTrue(m, "api service needs stop_grace_period")
        self.assertGreaterEqual(int(m.group(1)), 60)

    def test_strict_config_on_by_default_in_production_stack(self):
        # Compose already forces the vars to exist (':?'), but strength/demo/DEBUG checks only run
        # when PHARMACORE_STRICT_CONFIG=1. Production must fail fast, not boot with a warning.
        api = _api_block()
        self.assertIn("PHARMACORE_STRICT_CONFIG: ${PHARMACORE_STRICT_CONFIG:-1}", api)
        self.assertIn("PHARMACORE_STRICT_CONFIG", ENV_EXAMPLE)

    def test_the_compose_smoke_boots_the_production_default(self):
        """The one job that builds the real stack must boot it the way a pharmacy runs it.

        It used to write PHARMACORE_STRICT_CONFIG=0, so the fail-fast checks that stop a server starting on a
        weak secret, demo data or DEBUG logs never ran against the running stack, and the stack was proven in a
        configuration nobody deploys. The docs switch follows the same flag, so the job also proves the
        interactive API pages are off rather than assuming it."""
        job = CI.split("\n  compose-smoke:", 1)[1].split("\n  nightly-report:", 1)[0]
        self.assertIn("PHARMACORE_STRICT_CONFIG=1", job, "the production stack must boot with strict config on")
        self.assertNotIn("PHARMACORE_STRICT_CONFIG=0", job)
        self.assertIn("/openapi.json", job, "the job must prove the interactive API pages are off in production")

    def test_the_compose_smoke_walks_the_write_paths(self):
        """A stack that boots and answers a login is not a working pharmacy.

        The job proved serving: health, the web page, a login. Nothing wrote, so the first day a real pharmacy
        has - a medicine with its opening stock, a customer, a shift, a sale, the close, a setting, a backup -
        was never exercised against the production stack with demo data off."""
        job = CI.split("\n  compose-smoke:", 1)[1].split("\n  nightly-report:", 1)[0]
        self.assertIn("deploy/production_walk.py", job, "compose-smoke must run the write-path walk")
        walk = ROOT / "deploy" / "production_walk.py"
        self.assertTrue(walk.exists(), "deploy/production_walk.py is missing")
        text = walk.read_text(encoding="utf-8")
        for path in ("/medicines", "/customers", "/shifts/open", "/sales", "/security/backup", "/settings"):
            self.assertIn(path, text, f"the production walk no longer touches {path}")

    def test_the_single_page_app_fallback_is_pinned(self):
        """The built frontend ships with an empty API base: every call is same-origin, and every deep link
        (/pos, a bookmark, a refresh) has to come back with the app shell. Both are nginx rules, so both are
        pinned here as well as exercised by deploy/production_walk.py against the running stack."""
        nginx = (ROOT / "frontend" / "nginx.conf").read_text()
        self.assertRegex(nginx, r"location\s+/api/\s*\{[^}]*proxy_pass\s+http://api:8000", "nginx must proxy /api")
        self.assertIn("try_files $uri /index.html", nginx, "nginx must fall back to the SPA shell")
        walk = (ROOT / "deploy" / "production_walk.py").read_text(encoding="utf-8")
        for deep in ('"/pos"', '"/medicines"', "/assets/"):
            self.assertIn(deep, walk, f"the production walk no longer checks {deep}")

    def test_upgrade_doc_matches_alembic_reality(self):
        # The stack HAS Alembic (migrations/ 0001..) and app/safe_upgrade.py; the doc must not
        # still say "until we add Alembic" and must point updates at safe_upgrade.
        self.assertNotIn("لحد ما نضيف Alembic", DOC, "stale pre-Alembic note in deployment-docker.md")
        self.assertIn("safe_upgrade", DOC)


if __name__ == "__main__":
    unittest.main()
