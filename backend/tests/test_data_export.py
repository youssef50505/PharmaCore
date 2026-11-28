"""Owner data export: zip of CSVs + manifest, secrets blanked, audited, owner only, and loadable again."""
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_export_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'export.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DataExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def export(self):
        r = self.c.get("/api/admin/export/full", headers=login(self.c, "admin", "admin123"))
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.headers["content-type"], "application/zip")
        return zipfile.ZipFile(io.BytesIO(r.content))

    def test_owner_only(self):
        for user, pw in (("cashier", "cash123"), ("pharmacist", "pharma123"), ("inventory", "inv123")):
            self.assertEqual(self.c.get("/api/admin/export/full", headers=login(self.c, user, pw)).status_code, 403, user)
        self.assertEqual(self.c.get("/api/admin/export/full").status_code, 401)

    def test_contents_and_manifest(self):
        zf = self.export()
        names = set(zf.namelist())
        self.assertTrue({"manifest.json", "README.txt", "users.csv", "medicines.csv", "sales.csv", "audit_logs.csv"} <= names)
        self.assertNotIn("login_throttle.csv", names)
        m = json.loads(zf.read("manifest.json"))
        self.assertEqual(m["format_version"], 1)
        for table, info in m["tables"].items():
            rows = list(csv.reader(io.TextIOWrapper(zf.open(f"{table}.csv"), encoding="utf-8-sig", newline="")))
            self.assertEqual(len(rows) - 1, info["rows"], table)
            self.assertEqual(rows[0], [c["name"] for c in info["columns"]], table)
        self.assertGreater(m["tables"]["users"]["rows"], 0)
        self.assertGreater(m["tables"]["medicines"]["rows"], 0)

    def test_secrets_are_blank(self):
        zf = self.export()
        rows = list(csv.DictReader(io.TextIOWrapper(zf.open("users.csv"), encoding="utf-8-sig", newline="")))
        self.assertTrue(rows)
        for r in rows:
            self.assertEqual(r["password_hash"], "")
            self.assertEqual(r["pin_hash"], "")
        raw = b"".join(zf.read(n) for n in zf.namelist())
        self.assertNotIn(b"pbkdf2_sha256", raw)

    def test_export_is_audited(self):
        self.export()
        db = SessionLocal()
        try:
            e = db.query(AuditLog).filter(AuditLog.action == "DATA_EXPORTED").order_by(AuditLog.id.desc()).first()
        finally:
            db.close()
        self.assertIsNotNone(e)
        self.assertEqual(e.username, "admin")
        self.assertIn("tables", e.details)

    def test_temp_file_removed(self):
        before = set(Path(tempfile.gettempdir()).glob("pharmacore_export_*.zip"))
        self.export()
        after = set(Path(tempfile.gettempdir()).glob("pharmacore_export_*.zip"))
        self.assertEqual(after - before, set())

    def test_round_trip_into_empty_database(self):
        zf = self.export()
        zpath = TMP / "roundtrip.zip"
        zpath.write_bytes(self.c.get("/api/admin/export/full", headers=login(self.c, "admin", "admin123")).content)
        target = TMP / "restored.db"
        env = dict(os.environ, DATABASE_URL=f"sqlite:///{target.as_posix()}")
        p = subprocess.run([sys.executable, "scripts/import_export_zip.py", str(zpath), "--admin-password", "NewOwnerPw-9x"],
                           cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Row counts match", p.stdout)
        # a second import into the same, now filled, database is refused
        p2 = subprocess.run([sys.executable, "scripts/import_export_zip.py", str(zpath)],
                            cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(p2.returncode, 1)
        self.assertIn("empty database", p2.stdout)
        # the owner can sign in with the password given at import
        probe = (
            "import sys;sys.path.insert(0,'.');"
            "from fastapi.testclient import TestClient;from app.main import app;c=TestClient(app);"
            "r=c.post('/api/auth/login',json={'username':'admin','password':'NewOwnerPw-9x'});"
            "r2=c.post('/api/auth/login',json={'username':'cashier','password':'cash123'});"
            "print(r.status_code, r2.status_code)"
        )
        p3 = subprocess.run([sys.executable, "-c", probe], cwd=BACKEND, env=dict(env, PHARMACORE_DEMO_DATA="0"),
                            capture_output=True, text=True, timeout=120)
        self.assertTrue(p3.stdout.strip().endswith("200 401"), p3.stdout + p3.stderr)


if __name__ == "__main__":
    unittest.main()
