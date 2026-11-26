"""Settings: bad values are rejected before anything is saved, changes are audited, owner only."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_settings_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'settings.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.seed import seed_database  # noqa: E402


class SettingsTests(unittest.TestCase):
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
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def put(self, settings, role="admin"):
        return self.c.put("/api/settings", json={"settings": settings}, headers=self.h[role])

    def get(self):
        return self.c.get("/api/settings", headers=self.h["admin"]).json()

    def test_bad_wallet_fee_is_rejected_and_nothing_is_saved(self):
        before = self.get()
        r = self.put({"pharmacy_name_en": "Changed Name", "wallet_fee_pct": "abc"})
        self.assertEqual(r.status_code, 422)
        self.assertIn("wallet_fee_pct", r.json()["detail"])
        self.assertEqual(self.get()["pharmacy_name_en"], before["pharmacy_name_en"])

    def test_ranges_and_choices(self):
        for bad in ({"near_expiry_days": "0"}, {"near_expiry_days": "9999"}, {"near_expiry_days": "1.5"},
                    {"wallet_fee_pct": "101"}, {"wallet_fee_pct": "-1"}, {"wallet_fee_pct": "NaN"},
                    {"pricing_policy": "free"}, {"default_language": "fr"}, {"alert_low_stock": "yes"},
                    {"pharmacy_name_en": "   "}, {"auto_logout_minutes": "1"}, {"Bad Key!": "x"}):
            self.assertEqual(self.put(bad).status_code, 422, bad)

    def test_good_values_saved_and_normalised(self):
        r = self.put({"wallet_fee_pct": "1.50", "near_expiry_days": " 90 ", "pharmacy_name_en": "  PharmaCore Test  ", "alert_expiry": "0"})
        self.assertEqual(r.status_code, 200, r.text)
        s = self.get()
        self.assertEqual(s["wallet_fee_pct"], "1.5")
        self.assertEqual(s["near_expiry_days"], "90")
        self.assertEqual(s["pharmacy_name_en"], "PharmaCore Test")
        self.assertEqual(s["alert_expiry"], "0")
        self.put({"alert_expiry": "1"})

    def test_audit_records_old_and_new(self):
        self.put({"phone": "19099"})
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "SETTINGS_UPDATED").order_by(AuditLog.id.desc()).first()
            self.assertIn("phone", row.details)
            self.assertIn("19099", row.details)
        finally:
            db.close()

    def test_other_pages_keep_working(self):
        self.assertEqual(self.put({"assistant_can_purchase": "true"}).status_code, 200)
        self.assertEqual(self.put({"pharmacy_logo": "data:image/png;base64,AAAA"}).status_code, 200)
        self.assertEqual(self.put({"brand_new_flag": "x"}).status_code, 200)

    def test_cashier_cannot_write(self):
        self.assertEqual(self.put({"phone": "1"}, role="cashier").status_code, 403)


if __name__ == "__main__":
    unittest.main()
