"""Go-live readiness checks: each item fails on the unsafe state, passes on the safe one, and nothing is written."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_golive_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'golive.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.platform import go_live as gl  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, SystemSetting, User  # noqa: E402
from app.core.security import hash_password  # noqa: E402

TEST_BACKUP_DIR = TMP / "backups"
GOOD_KEY = "k" * 40


def status(item):
    return item["status"]


class GoLiveTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        self._demo = os.environ.get("PHARMACORE_DEMO_DATA")
        os.environ["PHARMACORE_DEMO_DATA"] = "0"

    def tearDown(self):
        self.db.close()
        if self._demo is None:
            os.environ["PHARMACORE_DEMO_DATA"] = "1"
        else:
            os.environ["PHARMACORE_DEMO_DATA"] = self._demo

    def _user(self, name, pw):
        b = self.db.query(Branch).first()
        if not b:
            b = Branch(name_en="Main", name_ar="الرئيسي", code="B1", is_main=True)
            self.db.add(b)
            self.db.flush()
        self.db.add(User(username=name, full_name_en=name, full_name_ar=name, password_hash=hash_password(pw), role="admin", branch_id=b.id))
        self.db.commit()

    def test_1_strict_config(self):
        bad = gl.check_strict_config({}, False)
        self.assertEqual(status(bad), "FAIL")
        self.assertIn("PHARMACORE_SECRET_KEY", bad["detail"])
        good = gl.check_strict_config({"PHARMACORE_SECRET_KEY": GOOD_KEY, "PHARMACORE_LOG_LEVEL": "INFO"}, False)
        self.assertEqual(status(good), "PASS")
        os.environ["PHARMACORE_DEMO_DATA"] = "1"
        self.assertEqual(status(gl.check_strict_config({"PHARMACORE_SECRET_KEY": GOOD_KEY}, False)), "FAIL")

    def test_2_demo_and_default_passwords(self):
        os.environ["PHARMACORE_DEMO_DATA"] = "1"
        self.assertEqual(status(gl.check_demo_off(self.db)), "FAIL")
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        self._user("admin", "admin123")
        self._user("cashier", "a-strong-unique-pass-9")
        self.assertEqual(status(gl.check_demo_off(self.db)), "FAIL")  # demo-style account present
        weak = gl.check_users_on_known_defaults(self.db)
        self.assertEqual(status(weak), "FAIL")
        self.assertIn("admin", weak["detail"])
        self.assertNotIn("cashier", weak["detail"])
        admin = self.db.query(User).filter_by(username="admin").one()
        admin.password_hash = hash_password("Owner-pass-2026-xyz")
        self.db.delete(self.db.query(User).filter_by(username="cashier").one())
        self.db.commit()
        self.assertEqual(status(gl.check_users_on_known_defaults(self.db)), "PASS")
        self.assertEqual(status(gl.check_demo_off(self.db)), "PASS")

    def test_3_backups(self):
        self.assertEqual(status(gl.check_backups(self.db)), "FAIL")  # schedule off
        self.db.add(SystemSetting(key="backup_auto_enabled", value="true"))
        self.db.commit()
        self.assertIn("no backup file", gl.check_backups(self.db)["detail"])
        from app.modules.platform.backups import create_backup_file
        create_backup_file()
        self.assertEqual(status(gl.check_backups(self.db)), "PASS")
        import time
        self.assertEqual(status(gl.check_backups(self.db, now=time.time() + 5 * 86400)), "FAIL")  # stale

    def test_4_integrity_and_summary(self):
        self.assertEqual(status(gl.check_integrity(self.db)), "PASS")
        s = gl.summarize([{"status": "PASS"}, {"status": "SKIP"}, {"status": "FAIL"}])
        self.assertEqual((s["ok"], s["failed"], s["not_run"], s["passed"]), (False, 1, 1, 1))

    def test_5_open_blockers_come_from_the_handoff_doc(self):
        b = gl.open_blockers()
        self.assertGreaterEqual(len(b), 10)
        self.assertTrue(b[0].startswith("1. "))

    def test_6_script_runs_read_only_and_exits_1_on_fail(self):
        backend = Path(__file__).resolve().parent.parent
        env = dict(os.environ, DATABASE_URL=engine.url.render_as_string(hide_password=False), PHARMACORE_DEMO_DATA="0")
        env.pop("PHARMACORE_SECRET_KEY", None)
        before = self.db.query(User).count()
        p = subprocess.run([sys.executable, "scripts/go_live_check.py"], cwd=backend, env=env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)  # no secret key, backups off
        self.assertIn("FAIL  Production config", p.stdout, p.stderr[-600:])
        self.assertIn("SKIP  verify.sh", p.stdout)
        self.assertIn("Open blockers in other lanes", p.stdout)
        self.assertEqual(self.db.query(User).count(), before)


if __name__ == "__main__":
    unittest.main()
