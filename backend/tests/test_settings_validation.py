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

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})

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

    def test_the_eta_primary_branch_is_a_setting_the_api_writes_and_the_builder_reads(self):
        """#2025: the key the builder reads has to be a key the settings API can write, and the value it writes has to
        be the value the builder resolves. A branch named here owns the unsuffixed ETA keys; every other branch does
        not inherit them, and a value that is not a branch id is refused instead of silently reading as branch 1."""
        from types import SimpleNamespace

        from app.modules.finance import einvoice_config

        other = 424242
        r = self.put({"eta_primary_branch_id": f"  {other}  ", "eta_branch_code": "BR-9"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.get()["eta_primary_branch_id"], str(other), "the stored value is not the one written")
        saved = self.get()
        self.assertEqual(einvoice_config.primary_branch_id(saved), other)
        self.assertEqual(einvoice_config.load_config(saved, SimpleNamespace(id=other)).branch_code, "BR-9",
                         "the named primary branch did not pick up the shared identity")
        self.assertEqual(einvoice_config.load_config(saved, SimpleNamespace(id=other + 1)).branch_code, "",
                         "another branch inherited the primary branch's identity")
        for bad in ("main branch", "0", "-3", "1.5"):
            self.assertEqual(self.put({"eta_primary_branch_id": bad}).status_code, 422, bad)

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

    def test_an_unknown_setting_is_refused_and_the_message_names_it_and_the_allowed_ones(self):
        """A key nothing reads used to be stored and answered with 200, so `vat_rate` looked like it set the tax
        rate while the till kept charging 0.00. The refusal has to say which key was wrong and which exist."""
        r = self.put({"brand_new_flag": "x"})
        self.assertEqual(r.status_code, 422, r.text)
        body = r.text
        self.assertIn("brand_new_flag", body)
        self.assertIn("tax_rate", body)
        self.assertIn("unknown setting", body)

    def test_cashier_cannot_write(self):
        self.assertEqual(self.put({"phone": "1"}, role="cashier").status_code, 403)


if __name__ == "__main__":
    unittest.main()


class NumberOrStringTests(unittest.TestCase):
    """The natural shape of a rate is a number. `{"tax_rate": 14}` and `{"tax_rate": "14"}` are the same request."""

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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_number_and_its_string_are_the_same_setting(self):
        for value in (14, "14", 14.0, "14.0"):
            r = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": {"tax_rate": value}})
            self.assertEqual(r.status_code, 200, f"{value!r}: {r.text[:200]}")
            stored = self.c.get("/api/settings", headers=self.h["admin"]).json()
            stored = stored.get("settings", stored)
            self.assertEqual(float(stored["tax_rate"]), 14.0, f"{value!r} stored as {stored['tax_rate']!r}")

    def test_the_range_is_checked_whatever_the_shape(self):
        for value in (101, "101", -1, "-1", "abc"):
            r = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": {"tax_rate": value}})
            self.assertEqual(r.status_code, 422, f"{value!r} was accepted: {r.text[:200]}")


class EveryEinvoiceSettingIsWritableTests(unittest.TestCase):
    """The e-invoice builder reads its settings from the settings table.

    If the closed whitelist does not know one of them, the settings screen answers 422 and the payload can never
    become ready - that is exactly how #2110 went red. This reads the builder's own key list, so a new ETA setting
    cannot land without a validator.
    """

    def test_every_key_the_builder_reads_can_be_written(self):
        import pathlib
        import re

        from app.modules.platform.settings_rules import VALIDATORS

        src = (pathlib.Path(__file__).resolve().parent.parent
               / "app" / "modules" / "finance" / "einvoice_config.py").read_text()
        keys = set(re.findall(r'_setting\(settings, "([a-z0-9_]+)"', src))
        keys |= set(re.findall(r'settings\.get\(\s*"(eta_[a-z0-9_]+)"', src))
        self.assertTrue(keys, "the scan found no keys, so it proves nothing")
        self.assertEqual(sorted(k for k in keys if k not in VALIDATORS), [],
                         "a key the e-invoice reads has no validator, so PUT /api/settings would refuse it")
