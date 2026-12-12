"""The application must import in a clean environment, before any database is touched.

On 28 November a commit reached main whose `eptts_api.py` used `MAX_LIMIT` without importing it. Nothing caught it on
the way in: the commit's own checks were red, the re-root commit that replaced the history was pushed with no checks at
all, and main could not start for two and a half hours until the import was added back. Every backend test imports
`app.main`, so the suite would have failed - but only after a shard had spent its twenty minutes getting there, and the
failure reads as one broken test among hundreds.

This runs the import the way a deployment does: a fresh interpreter, a clean environment, a directory with nothing in
it, no database. It fails in about a second and it says which module broke.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent

PROBE = (
    "import app.main\n"
    "from app.api.router_registry import ROUTERS\n"
    "routes = [r for r in app.main.app.routes if getattr(r, 'path', '').startswith('/api/')]\n"
    "print(len(ROUTERS))\n"
    "print(len(routes))\n"
)


class TheAppImportsWithoutADatabase(unittest.TestCase):
    def test_a_clean_interpreter_can_import_the_app_and_it_has_routes(self):
        with tempfile.TemporaryDirectory() as work:
            env = {k: v for k, v in os.environ.items() if not k.startswith(("PHARMACORE_", "DATABASE_"))}
            env["PYTHONPATH"] = str(BACKEND)
            env.pop("PYTHONSTARTUP", None)
            done = subprocess.run([sys.executable, "-c", PROBE], cwd=work, env=env,
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0,
                             "the app does not import in a clean environment:\n" + (done.stderr or "")[-3000:])
            lines = (done.stdout or "").strip().splitlines()
            registry, mounted = int(lines[-2]), int(lines[-1])
            # The import is the assertion; these two numbers say what came with it, so a registry that silently
            # stopped loading its routers is visible instead of passing as "it imported". The count of mounted /api
            # routes depends on the environment (a bare interpreter registers the app's own two), so it is reported,
            # not asserted against a number.
            self.assertGreater(registry, 20, f"only {registry} routers were imported by the registry")
            self.assertGreater(mounted, 0, f"the app imported {registry} routers but mounted no /api route")
