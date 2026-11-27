"""Run the probe-route tests and the auth matrix in ONE process, as CI does."""
import subprocess
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent


class ProbeIsolation(unittest.TestCase):
    def test_matrix_after_probe_tests_in_one_process(self):
        p = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                            "tests/test_race_unique_create.py", "tests/test_auth_matrix.py"],
                           cwd=BACKEND, capture_output=True, text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stdout[-1500:])


if __name__ == "__main__":
    unittest.main()
