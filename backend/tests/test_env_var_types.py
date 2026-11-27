"""Numeric environment variables must fail fast with a message that NAMES the variable.

Today a typo like PHARMACORE_DB_POOL_SIZE=ten crashes at import time with a bare
ValueError ("invalid literal for int()") that never says which variable is wrong. On a
pharmacy machine that reads as "the app is broken" instead of "fix this line in .env"."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.envvars import env_float, env_int  # noqa: E402


class EnvVarTypes(unittest.TestCase):
    def test_unset_returns_default(self):
        self.assertEqual(env_int("NO_SUCH_VAR_X", 10), 10)
        self.assertEqual(env_float("NO_SUCH_VAR_X", 2.5), 2.5)

    def test_valid_values(self):
        os.environ["PC_T_INT"] = "42"
        os.environ["PC_T_FLOAT"] = "1.5"
        try:
            self.assertEqual(env_int("PC_T_INT", 0), 42)
            self.assertEqual(env_float("PC_T_FLOAT", 0.0), 1.5)
        finally:
            del os.environ["PC_T_INT"], os.environ["PC_T_FLOAT"]

    def test_bad_value_names_the_variable(self):
        os.environ["PHARMACORE_DB_POOL_SIZE"] = "ten"
        try:
            with self.assertRaises(ValueError) as cm:
                env_int("PHARMACORE_DB_POOL_SIZE", 10)
            msg = str(cm.exception)
            self.assertIn("PHARMACORE_DB_POOL_SIZE", msg, "the error must name the variable")
            self.assertIn("ten", msg, "the error must show the bad value")
        finally:
            del os.environ["PHARMACORE_DB_POOL_SIZE"]

    def test_out_of_range_names_the_variable(self):
        os.environ["PHARMACORE_EXPORT_BURST"] = "0"
        try:
            with self.assertRaises(ValueError) as cm:
                env_int("PHARMACORE_EXPORT_BURST", 10, minimum=1)
            self.assertIn("PHARMACORE_EXPORT_BURST", str(cm.exception))
        finally:
            del os.environ["PHARMACORE_EXPORT_BURST"]

    def test_import_time_failure_is_actionable(self):
        # Reproduce the real boot failure: a bad value must surface the variable name
        # even when parsing happens at module import.
        env = dict(os.environ, PHARMACORE_SLOW_MS="slow")
        r = subprocess.run(
            [sys.executable, "-c", "import app.core.requestctx"], cwd=ROOT,
            env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("PHARMACORE_SLOW_MS", r.stderr, "import crash must name the offending variable")
        self.assertIn("slow", r.stderr)


if __name__ == "__main__":
    unittest.main()
