"""Startup warnings for unsafe production settings."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config_checks import blocking_config_errors, deployment_warnings, strict_enabled  # noqa: E402


class ConfigChecks(unittest.TestCase):
    def test_sqlite_dev_is_quiet(self):
        self.assertEqual(deployment_warnings(True, True, ["http://localhost:5173"]), [])

    def test_postgres_with_demo_data_warns(self):
        w = deployment_warnings(False, True, ["https://pharmacy.example.com"])
        self.assertEqual(len(w), 1)
        self.assertIn("DEMO_DATA", w[0])

    def test_postgres_with_local_cors_warns(self):
        w = deployment_warnings(False, False, ["http://localhost:5173", "http://127.0.0.1:5173"])
        self.assertEqual(len(w), 1)
        self.assertIn("CORS", w[0])

    def test_clean_production_is_quiet(self):
        self.assertEqual(deployment_warnings(False, False, ["https://pharmacy.example.com"]), [])


GOOD = dict(is_sqlite=False, demo_enabled=False, secret_key_env="x" * 48, admin_password_env="a-strong-owner-passphrase", log_level="INFO")


class StrictConfigChecks(unittest.TestCase):
    def test_off_by_default_never_blocks(self):
        bad = dict(GOOD, demo_enabled=True, secret_key_env="", admin_password_env="admin123", log_level="DEBUG")
        self.assertEqual(blocking_config_errors(strict=False, **bad), [])
        self.assertFalse(strict_enabled(None))
        self.assertFalse(strict_enabled(""))
        self.assertTrue(strict_enabled("1"))
        self.assertTrue(strict_enabled(" True "))

    def test_clean_config_passes(self):
        self.assertEqual(blocking_config_errors(strict=True, **GOOD), [])

    def test_each_problem_blocks(self):
        for patch, word in (
            ({"secret_key_env": ""}, "SECRET_KEY"),
            ({"secret_key_env": "short"}, "SECRET_KEY"),
            ({"secret_key_env": "a-long-random-string"}, "SECRET_KEY"),
            ({"demo_enabled": True}, "DEMO_DATA"),
            ({"admin_password_env": "admin123"}, "ADMIN_PASSWORD"),
            ({"admin_password_env": "short"}, "ADMIN_PASSWORD"),
            ({"log_level": "debug"}, "LOG_LEVEL"),
        ):
            errs = blocking_config_errors(strict=True, **dict(GOOD, **patch))
            self.assertEqual(len(errs), 1, (patch, errs))
            self.assertIn(word, errs[0])

    def test_unset_admin_password_is_allowed(self):
        self.assertEqual(blocking_config_errors(strict=True, **dict(GOOD, admin_password_env="")), [])


class StartupRefusal(unittest.TestCase):
    """The real app refuses to boot under strict mode with a bad config, before touching the database."""

    def test_app_refuses_to_start(self):
        import os
        import subprocess
        import tempfile

        env = dict(os.environ, PHARMACORE_STRICT_CONFIG="1", PHARMACORE_SECRET_KEY="", PHARMACORE_DEMO_DATA="1",
                   DATABASE_URL="sqlite:///" + tempfile.mkdtemp(prefix="pc_strict_") + "/s.db")
        code = ("from fastapi.testclient import TestClient\nfrom app.main import app\n"
                "try:\n    with TestClient(app): pass\nexcept RuntimeError as e:\n    print('REFUSED', e)\n")
        out = subprocess.run([sys.executable, "-c", code], cwd=str(Path(__file__).resolve().parent.parent), env=env, capture_output=True, text=True, timeout=60)
        self.assertIn("REFUSED", out.stdout, out.stdout + out.stderr)
        self.assertIn("SECRET_KEY", out.stdout)


if __name__ == "__main__":
    unittest.main()
