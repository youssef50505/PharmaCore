"""The PostgreSQL restore drill script: refuses a non-PostgreSQL URL (always runs) and, when
PHARMACORE_TEST_PG points at a scratch PostgreSQL database, dumps it, restores into a fresh database,
compares every table and logs in on the copy (opt-in, like test_backup_postgres.py)."""
import os
import subprocess
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
SCRIPT = BACKEND / "scripts" / "pg_restore_drill.py"


def run_drill(url, **extra):
    env = dict(os.environ, DATABASE_URL=url, **extra)
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=str(BACKEND), env=env, capture_output=True, text=True, timeout=300)


class DrillGuard(unittest.TestCase):
    def test_refuses_sqlite(self):
        p = run_drill("sqlite:////tmp/none.db")
        self.assertEqual(p.returncode, 1)
        self.assertIn("PostgreSQL", p.stdout)


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class DrillOnPostgres(unittest.TestCase):
    def test_fresh_restore_matches_and_login_works(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
        sys.path.insert(0, str(BACKEND))
        from app.core.database import Base
        from app.modules.platform.seed import seed_database

        url = os.environ["PHARMACORE_TEST_PG"]
        eng = create_engine(url, future=True)
        Base.metadata.drop_all(bind=eng)  # the URL is a scratch database by contract
        Base.metadata.create_all(bind=eng)
        db = sessionmaker(bind=eng)()
        try:
            seed_database(db)
        finally:
            db.close()
            eng.dispose()
        p = run_drill(url, DRILL_LOGIN="admin:admin123")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("all tables match", p.stdout)
        self.assertIn("login on restored copy: OK", p.stdout)
        self.assertIn("PASS", p.stdout)


if __name__ == "__main__":
    unittest.main()
