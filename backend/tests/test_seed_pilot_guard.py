"""scripts/seed_pilot.py must not be able to drop a real database.

The script fills a scratch database with pilot-size data and, with --reset, drops every table first. A
docstring warning is not a guard: the target is checked (its name has to look like a scratch database, or be a
sqlite file inside the repo), and --reset additionally demands --i-know-this-drops-everything. These tests run
the script the way a person would, as a subprocess.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPT = ROOT / "scripts" / "seed_pilot.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=300)


class SeedPilotGuardTests(unittest.TestCase):
    def test_a_production_looking_database_is_refused_even_with_the_flag(self):
        r = run("--database", "postgresql://pharmacore:secret@db.pharmacore.example/pharmacore",
                "--reset", "--i-know-this-drops-everything")
        self.assertNotEqual(r.returncode, 0, "the script accepted a production database")
        self.assertIn("refusing", r.stderr.lower())
        self.assertNotIn("seeded in", r.stdout)

    def test_reset_without_the_flag_is_refused_on_a_scratch_database(self):
        with tempfile.TemporaryDirectory(prefix="pilot_") as tmp:
            url = f"sqlite:///{Path(tmp, 'pilot.db').as_posix()}"
            r = run("--database", url, "--reset", "--customers", "2")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("i-know-this-drops-everything", r.stderr)

    def test_a_scratch_database_with_the_flag_runs(self):
        with tempfile.TemporaryDirectory(prefix="pilot_") as tmp:
            url = f"sqlite:///{Path(tmp, 'pilot.db').as_posix()}"
            r = run("--database", url, "--reset", "--i-know-this-drops-everything",
                    "--customers", "3", "--medicines", "14", "--sales", "4", "--suppliers", "1",
                    "--purchase-orders", "1")
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertIn("seeded in", r.stdout)


if __name__ == "__main__":
    unittest.main()
