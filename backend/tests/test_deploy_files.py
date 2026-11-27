"""Deployment files stay consistent: the API image's pg client matches the database image, the API runs as a
non-root user with a healthcheck, and data, backups and the database each have a named volume."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "backend" / "Dockerfile").read_text()
COMPOSE = (ROOT / "docker-compose.yml").read_text()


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


if __name__ == "__main__":
    unittest.main()
