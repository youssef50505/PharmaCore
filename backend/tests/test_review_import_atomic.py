"""A failed import (row count mismatch) must not leave a half-filled database behind."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent


class ImportAtomic(unittest.TestCase):
    def test_mismatch_rolls_back(self):
        tmp = Path(tempfile.mkdtemp(prefix="pharmacore_imp_"))
        z = tmp / "bad.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"format_version": 1, "tables": {"users": {"rows": 5}}}))
            zf.writestr("users.csv", "id,username,password_hash,full_name_en,full_name_ar,role\n1,admin,x,Admin,Admin,admin\n")
        db = tmp / "t.db"
        env = dict(os.environ, DATABASE_URL=f"sqlite:///{db.as_posix()}")
        p = subprocess.run([sys.executable, "scripts/import_export_zip.py", str(z)], cwd=BACKEND, env=env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("ROW COUNT MISMATCH", p.stdout)
        con = sqlite3.connect(db)
        try:
            self.assertEqual(con.execute("select count(*) from users").fetchone()[0], 0)
        finally:
            con.close()

    def test_matching_counts_commit(self):
        tmp = Path(tempfile.mkdtemp(prefix="pharmacore_imp_"))
        z = tmp / "ok.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"format_version": 1, "tables": {"users": {"rows": 1}}}))
            zf.writestr("users.csv", "id,username,password_hash,full_name_en,full_name_ar,role\n1,admin,x,Admin,Admin,admin\n")
        db = tmp / "t.db"
        env = dict(os.environ, DATABASE_URL=f"sqlite:///{db.as_posix()}")
        p = subprocess.run([sys.executable, "scripts/import_export_zip.py", str(z), "--admin-password", "NewOwnerPw-9x"],
                           cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Row counts match", p.stdout)
        con = sqlite3.connect(db)
        try:
            self.assertEqual(con.execute("select count(*) from users").fetchone()[0], 1)
            self.assertNotEqual(con.execute("select password_hash from users").fetchone()[0], "x")
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
