"""Startup warnings for unsafe production settings."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config_checks import deployment_warnings  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
