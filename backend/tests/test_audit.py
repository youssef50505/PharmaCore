"""Audit trail: price edits are logged with old and new value, filters work, admin only."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_aud_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'aud.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import ExactTestClient, login_headers  # noqa: E402


class AuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = ExactTestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_price_change_logged_and_filters(self):
        db = SessionLocal()
        try:
            med = db.query(Medicine).first()
            mid, old = med.id, med.selling_price
        finally:
            db.close()
        r = self.c.put(f"/api/medicines/{mid}", json={"selling_price": old + 7}, headers=self.h["pharmacist"])  # +9.3% on the seeded price: inside the limit, no approval needed
        self.assertEqual(r.status_code, 200, r.text)
        logs = self.c.get("/api/security/audit-logs?group=prices", headers=self.h["admin"]).json()
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["username"], "pharmacist")
        self.assertIn(f"{old} -> {old + 7}", logs[0]["details"])
        self.assertEqual(logs[0]["severity"], "warning")
        # same value again: no new price log
        self.c.put(f"/api/medicines/{mid}", json={"selling_price": old + 7}, headers=self.h["pharmacist"])
        self.assertEqual(len(self.c.get("/api/security/audit-logs?group=prices", headers=self.h["admin"]).json()), 1)
        self.assertGreaterEqual(len(self.c.get("/api/security/audit-logs?username=pharmacist", headers=self.h["admin"]).json()), 1)
        self.assertEqual(len(self.c.get("/api/security/audit-logs?username=nobody", headers=self.h["admin"]).json()), 0)
        self.assertEqual(self.c.get("/api/security/audit-logs?group=bad", headers=self.h["admin"]).status_code, 400)
        self.assertEqual(self.c.get("/api/security/audit-logs", headers=self.h["pharmacist"]).status_code, 403)

    def test_search_q_treats_wildcards_as_literal_text(self):
        # a % or _ typed into the audit search must match that character, not act as a SQL wildcard
        db = SessionLocal()
        try:
            med = db.query(Medicine).first()
            mid, old = med.id, med.selling_price
        finally:
            db.close()
        r = self.c.put(f"/api/medicines/{mid}", json={"selling_price": old + 13}, headers=self.h["pharmacist"])  # +17.3%: still inside the limit
        self.assertEqual(r.status_code, 200, r.text)

        needle = f"{old + 13}"  # the new price appears verbatim in the logged details
        hits = self.c.get(f"/api/security/audit-logs?q={needle}", headers=self.h["admin"]).json()
        self.assertGreaterEqual(len(hits), 1, "a literal substring must still find the row")

        # same length as the needle, but all wildcards: pre-fix this returned every row
        wild = "_" * len(needle)
        self.assertEqual(self.c.get(f"/api/security/audit-logs?q={wild}", headers=self.h["admin"]).json(), [])
        self.assertEqual(self.c.get(f"/api/security/audit-logs?q={needle}%25", headers=self.h["admin"]).json(), [])
        # a bare % is still a character, not "match everything": it finds the rows whose details really carry one -
        # the price-change line now records the percentage it moved - and no others
        pct_hits = self.c.get("/api/security/audit-logs?q=%25", headers=self.h["admin"]).json()
        self.assertEqual({h["action"] for h in pct_hits}, {"MEDICINE_PRICE_CHANGED"}, pct_hits)


if __name__ == "__main__":
    unittest.main()
