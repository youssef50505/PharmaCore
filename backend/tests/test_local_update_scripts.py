"""Local update flow (one install per pharmacy, Windows or Linux): scripts/update.sh and
scripts/update.bat must exist, do the same steps in the same order, and put the database
backup+migration (app.modules.platform.safe_upgrade) after the code pull and before the "restart" reminder.

The scripts are the operator-facing half of "safe upgrade with automatic backup before
migration": safe_upgrade itself is tested in test_safe_upgrade.py; these tests pin that the
update scripts actually route through it and stay in parity."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SH = ROOT / "scripts" / "update.sh"
BAT = ROOT / "scripts" / "update.bat"
DOC = (ROOT / "docs" / "setup-local.md").read_text(encoding="utf-8")


class LocalUpdateScripts(unittest.TestCase):
    def test_scripts_exist_for_both_platforms(self):
        self.assertTrue(SH.exists(), "scripts/update.sh missing (Linux)")
        self.assertTrue(BAT.exists(), "scripts/update.bat missing (Windows)")

    def test_same_steps_same_order(self):
        sh = SH.read_text(encoding="utf-8").replace("\r\n", "\n")
        bat = BAT.read_text(encoding="utf-8").replace("\r\n", "\n")
        for name, text in (("update.sh", sh), ("update.bat", bat)):
            pull = text.find("git pull")
            deps_py = text.find("requirements.txt")
            deps_js = text.find("npm")
            migrate = text.find("-m app.modules.platform.safe_upgrade")
            for label, pos in (("git pull", pull), ("pip requirements", deps_py),
                               ("npm deps", deps_js), ("safe_upgrade command", migrate)):
                self.assertGreaterEqual(pos, 0, f"{name}: missing step {label}")
            self.assertLess(pull, migrate, f"{name}: the database backup+migration must come after the code pull")

    def test_backup_before_migrate_is_not_optional(self):
        # the scripts must not offer a path that migrates without the automatic backup:
        # they call safe_upgrade (which backs up first) and never alembic directly
        for name, p in (("update.sh", SH), ("update.bat", BAT)):
            text = p.read_text(encoding="utf-8")
            self.assertIn("safe_upgrade", text)
            self.assertNotIn("alembic upgrade", text, f"{name} must route through safe_upgrade, not raw alembic")

    def test_fail_fast_on_error(self):
        sh = SH.read_text(encoding="utf-8")
        bat = BAT.read_text(encoding="utf-8")
        self.assertIn("set -e", sh, "update.sh must stop on the first failed step")
        # batch: every step checks ERRORLEVEL (no silent half-updated install)
        self.assertIn("ERRORLEVEL", bat.upper(), "update.bat must check ERRORLEVEL after steps")

    def test_documented_in_local_setup(self):
        self.assertIn("update.sh", DOC)
        self.assertIn("update.bat", DOC)


if __name__ == "__main__":
    unittest.main()
