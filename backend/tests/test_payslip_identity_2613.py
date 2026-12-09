"""A payslip prints the seller that stood when its payroll month closed (#2613).

Measured before this change: the payslip printed the shop name from Settings at the moment it was generated and no
tax number, address or phone at all, so a March payslip reprinted in July carried July's name and neither version
could be shown to an inspector as the paper the employee was handed.

A payslip has no row of its own - the payroll month is the document - so its identity is frozen on the month when the
month is locked, one frozen identity per month. A month that is not locked has none and is not given one: it prints
today's settings and says so on the paper, so a draft is never mistaken for the issued slip.

These assert what the printer is handed, which is what the paper prints: `build_payslips_pdf` is captured in its own
module, because the service imports it at call time. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payslipid_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payslipid.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.hr import attendance_report_service  # noqa: E402
from app.modules.hr import payslip as payslip_module  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.document_identity import IDENTITY_NOT_FROZEN_NOTE_AR  # noqa: E402
from support import login_headers  # noqa: E402


class PayslipSellerIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            self.user_id = db.query(User).first().id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})

    def _settings(self):
        r = self.c.get("/api/settings", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        return body.get("settings", body)

    def _set_tax(self, number):
        current = dict(self._settings())
        current["tax_number"] = number
        r = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": current})
        self.assertEqual(200, r.status_code, r.text)

    def _printed(self, month):
        """What the printer is handed for this month: the settings and the sentence the paper carries."""
        seen = {}
        real = payslip_module.build_payslips_pdf

        def fake(employees, m, settings, lang="ar", identity_note=""):
            seen.update({"month": m, "settings": settings, "lang": lang, "note": identity_note})
            return b"%PDF-1.4 captured"

        payslip_module.build_payslips_pdf = fake
        db = SessionLocal()
        try:
            user = db.get(User, self.user_id)
            attendance_report_service.payslips(month, None, "ar", "pdf", db, user)
        finally:
            payslip_module.build_payslips_pdf = real
            db.close()
        return seen

    def test_a_locked_month_prints_the_seller_it_closed_under(self):
        self._set_tax("111-222-333")
        r = self.c.post("/api/payroll/lock", headers=self.h["admin"], json={"month": "2026-11", "note": "closed"})
        self.assertEqual(200, r.status_code, r.text)
        self._set_tax("999-888-777")  # the owner changes the number after the month closed

        printed = self._printed("2026-11")
        self.assertEqual("111-222-333", printed["settings"]["tax_number"],
                         "the slip prints the shop the month was closed under, not today's")
        self.assertEqual("", printed["note"], "a locked month has a frozen identity, so there is nothing to disclaim")

    def test_a_month_that_is_not_locked_prints_today_and_says_so(self):
        self._set_tax("999-888-777")
        printed = self._printed("2026-12")
        self.assertEqual("999-888-777", printed["settings"]["tax_number"],
                         "an unlocked month has no frozen identity, so today's settings are all there is")
        self.assertEqual(IDENTITY_NOT_FROZEN_NOTE_AR, printed["note"],
                         "a draft payslip must say it is not the paper an employee was handed")


if __name__ == "__main__":
    unittest.main()
