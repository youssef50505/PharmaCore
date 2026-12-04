"""Startup warnings for unsafe production settings."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config_checks import (  # noqa: E402
    api_docs_enabled,
    admin_password_problem,
    blocking_config_errors,
    deployment_warnings,
    secret_key_problem,
    strict_enabled,
)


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

    def test_wildcard_cors_origin_warns_on_any_database(self):
        # "*" lets any website's script call the API from a pharmacy browser; the API also allows credentials.
        for sqlite in (True, False):
            w = deployment_warnings(sqlite, False, ["*"])
            self.assertEqual(len(w), 1, w)
            self.assertIn("*", w[0])
            self.assertIn("CORS", w[0])

    def test_clean_production_is_quiet(self):
        self.assertEqual(deployment_warnings(False, False, ["https://pharmacy.example.com"]), [])


GOOD = dict(is_sqlite=False, demo_enabled=False, secret_key_issue=None, admin_password_weak=False, log_level="INFO")


class StrictConfigChecks(unittest.TestCase):
    def test_off_by_default_never_blocks(self):
        bad = dict(GOOD, demo_enabled=True, secret_key_issue="missing", admin_password_weak=True, log_level="DEBUG")
        self.assertEqual(blocking_config_errors(strict=False, **bad), [])
        self.assertFalse(strict_enabled(None))
        self.assertFalse(strict_enabled(""))
        self.assertTrue(strict_enabled("1"))
        self.assertTrue(strict_enabled(" True "))

    def test_clean_config_passes(self):
        self.assertEqual(blocking_config_errors(strict=True, **GOOD), [])

    def test_each_problem_blocks(self):
        for patch, word in (
            ({"secret_key_issue": "missing"}, "SECRET_KEY"),
            ({"secret_key_issue": "weak"}, "SECRET_KEY"),
            ({"demo_enabled": True}, "DEMO_DATA"),
            ({"admin_password_weak": True}, "ADMIN_PASSWORD"),
            ({"log_level": "debug"}, "LOG_LEVEL"),
        ):
            errs = blocking_config_errors(strict=True, **dict(GOOD, **patch))
            self.assertEqual(len(errs), 1, (patch, errs))
            self.assertIn(word, errs[0])

    def test_unset_admin_password_is_allowed(self):
        self.assertEqual(blocking_config_errors(strict=True, **dict(GOOD, admin_password_weak=False)), [])

    def test_verdict_helpers_judge_without_keeping_the_secret(self):
        secret = "x7" * 24
        password = "sup3r-secret-owner-value"
        self.assertIsNone(secret_key_problem(secret))
        self.assertFalse(admin_password_problem(password))
        self.assertEqual(secret_key_problem(""), "missing")
        self.assertEqual(secret_key_problem("short"), "weak")
        self.assertEqual(secret_key_problem("a-long-random-string"), "weak")
        self.assertTrue(admin_password_problem("admin123"))
        self.assertTrue(admin_password_problem("short"))
        self.assertFalse(admin_password_problem(""))  # unset means "keep current", not a problem
        # a verdict word is all that ever leaves the helpers: the values themselves cannot leak downstream
        verdicts = {secret_key_problem(secret), secret_key_problem(""), str(admin_password_problem(password)), str(admin_password_problem("admin123"))}
        for v in verdicts:
            self.assertNotIn(secret, v or "")
            self.assertNotIn(password, v or "")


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


class ApiDocsSwitch(unittest.TestCase):
    """/docs, /redoc and /openapi.json list every endpoint: on for development, off in production by default."""

    def test_default_is_on_for_dev_and_off_in_strict_mode(self):
        self.assertTrue(api_docs_enabled(None, None))
        self.assertFalse(api_docs_enabled(None, "1"))
        self.assertFalse(api_docs_enabled("", "true"))

    def test_explicit_switch_wins_either_way(self):
        self.assertFalse(api_docs_enabled("0", None))
        self.assertFalse(api_docs_enabled("off", None))
        self.assertTrue(api_docs_enabled("1", "1"))
        self.assertTrue(api_docs_enabled("yes", "1"))

    def test_unknown_value_falls_back_to_the_safe_default(self):
        self.assertFalse(api_docs_enabled("maybe", "1"))
        self.assertTrue(api_docs_enabled("maybe", None))

    def test_the_running_app_hides_the_pages_when_switched_off(self):
        import os
        import subprocess
        code = (
            "import os,tempfile;d=tempfile.mkdtemp();os.environ['DATABASE_URL']='sqlite:///'+d+'/t.db';"
            "from fastapi.testclient import TestClient;from app.main import app;c=TestClient(app);"
            "print([c.get(p).status_code for p in ('/docs','/redoc','/openapi.json','/api/health')])"
        )
        base = dict(os.environ, PHARMACORE_DEMO_DATA="0")
        backend = Path(__file__).resolve().parent.parent
        off = subprocess.run([sys.executable, "-c", code], cwd=backend, env=dict(base, PHARMACORE_API_DOCS="0"), capture_output=True, text=True, timeout=120)
        self.assertIn("[404, 404, 404, 200]", off.stdout, off.stdout + off.stderr[-800:])
        on = subprocess.run([sys.executable, "-c", code], cwd=backend, env=dict(base, PHARMACORE_API_DOCS="1"), capture_output=True, text=True, timeout=120)
        self.assertIn("[200, 200, 200, 200]", on.stdout, on.stdout + on.stderr[-800:])
