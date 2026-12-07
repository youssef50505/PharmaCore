"""Verified rule: the VAT return is the ledger on two months, and closing or reopening a month does not move it. A credit note reverses the VAT once, in the month it is issued, never in the invoice's month."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_vat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'v.db').as_posix()}"
# the e-invoice tests need the ETA credentials the app reads at import time; the rest ignore them
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "verified-client")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "verified-secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "verified-key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.core.clock as clock  # noqa: E402
from support import move_calendar  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

TODAY = date(2026, 12, 7)


class VerifiedVat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        # every test starts on the fixed day with a clean shop of its own, so one test's sales can
        # never change another test's numbers
        move_calendar(TODAY)
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        # the clean seed is asked for around the call only: the demo seed carries its own sales history,
        # and leaving the flag set would change every other test module that imports after this one
        before = {key: os.environ.get(key) for key in ("PHARMACORE_DEMO_DATA", "PHARMACORE_ADMIN_PASSWORD")}
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "admin12345"
        try:
            self.seed()
        finally:
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        login = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin12345"})
        self.assertEqual(login.status_code, 200, f"the owner login failed: {login.status_code} {login.text}")
        self.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened = self.client.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 0}, headers=self.h)
        assert opened.status_code == 200, f"opening the shift failed: {opened.status_code} {opened.text}"

    def seed(self):
        with SessionLocal() as db:
            seed_database(db)
            medicine = Medicine(name_en="VERIFIED-MED", name_ar="دواء", barcode="6221031000099",
                                purchase_price=60, selling_price=100, min_stock=0,
                                tax_treatment="shop", tax_reason_code="shop_default")
            db.add(medicine)
            db.flush()
            batch = MedicineBatch(medicine_id=medicine.id, branch_id=1, batch_number="VB1",
                                  expiry_date=date(2028, 1, 1), quantity=100, initial_quantity=100,
                                  purchase_price=60, selling_price=100, status="active")
            db.add(batch)
            db.commit()
            self.mid, self.bat = medicine.id, batch.id

    def call(self, method, path, body=None, headers=None):
        r = self.client.request(method, path, json=body, headers=headers or self.h)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    def sale(self, quantity=2, price=100, **extra):
        body = {"branch_id": 1, "items": [{"medicine_id": self.mid, "quantity": quantity}],
                 "payment_method": "cash", "amount_paid": 228}
        body.update(extra)
        status, sale = self.call("POST", "/api/sales", body)
        self.assertEqual(status, 200, f"sale setup failed: {status} {sale}")
        return sale
    def vat(self, month="2026-12"):
        status, rep = self.call("GET", f"/api/reports/vat?month={month}")
        self.assertEqual(status, 200, f"VAT return failed: {status} {rep}")
        return rep

    def vat_account(self, month="2026-12"):
        import calendar
        year, mon = (int(part) for part in month.split("-"))
        last_day = calendar.monthrange(year, mon)[1]
        status, tb = self.call("GET", f"/api/ledger/trial-balance?date_from={month}-01&date_to={month}-{last_day:02d}")
        self.assertEqual(status, 200, f"trial balance failed: {status} {tb}")
        for account in tb.get("accounts", []):
            if account.get("code") == "2100":
                return round(abs(float(account.get("balance") or 0)), 2)
        return 0.0

    def november_sale(self):
        move_calendar(date(2026, 11, 20))
        sale = self.sale()
        self.assertTrue(str(sale.get("created_at", "")).startswith("2026-11"),
                        f"the sale was not dated in November: created_at {sale.get('created_at')}")
        move_calendar(TODAY)  # December: November is now a past month
        return sale

    def test_the_return_matches_the_ledger_and_closing_does_not_move_it(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        self.november_sale()
        before = self.vat("2026-11")
        self.assertAlmostEqual(before["tax_collected"], 28.0, 2,
                               f"the November return shows tax_collected {before['tax_collected']:.2f}, expected 28.00")
        self.assertAlmostEqual(before["net_tax_due"], 28.0, 2,
                               f"the November return shows net_tax_due {before['net_tax_due']:.2f}, expected 28.00")
        in_books = self.vat_account("2026-11")
        self.assertAlmostEqual(in_books, before["tax_collected"], 2,
                               f"account 2100 holds {in_books:.2f} for November while the return says {before['tax_collected']:.2f}")
        status, closed = self.call("POST", "/api/ledger/periods/2026-11/close", {"note": "verified"})
        self.assertEqual(status, 200, f"closing November failed: {status} {closed}")
        after_close = self.vat("2026-11")
        self.assertAlmostEqual(after_close["net_tax_due"], before["net_tax_due"], 2,
                               f"closing the month moved the return: {before['net_tax_due']:.2f} -> {after_close['net_tax_due']:.2f}")
        status, reopened = self.call("POST", "/api/ledger/periods/2026-11/reopen", {"reason": "verified"})
        self.assertEqual(status, 200, f"reopening November failed: {status} {reopened}")
        after_reopen = self.vat("2026-11")
        self.assertAlmostEqual(after_reopen["net_tax_due"], before["net_tax_due"], 2,
                               f"reopening the month moved the return: {before['net_tax_due']:.2f} -> {after_reopen['net_tax_due']:.2f}")

    def test_a_credit_note_reverses_the_vat_once_and_in_the_month_it_is_issued(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        sale = self.november_sale()
        november_before = self.vat("2026-11")
        self.assertAlmostEqual(november_before["net_tax_due"], 28.0, 2,
                               f"November should carry 28.00 of VAT, got {november_before['net_tax_due']:.2f}")
        status, ret = self.call("POST", f"/api/sales/{sale['id']}/returns",
                                {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 2}], "reason": "verified"})
        self.assertEqual(status, 200, f"the return failed: {status} {ret}")
        november_after = self.vat("2026-11")
        december = self.vat("2026-12")
        self.assertAlmostEqual(november_after["net_tax_due"], november_before["net_tax_due"], 2,
                               f"a December credit note changed November: {november_before['net_tax_due']:.2f} -> {november_after['net_tax_due']:.2f}")
        self.assertAlmostEqual(december["tax_refunded"], 28.0, 2,
                               f"December shows tax_refunded {december['tax_refunded']:.2f}, expected 28.00")
        self.assertAlmostEqual(december["net_tax_due"], -28.0, 2,
                               f"December should carry the 28.00 credit as refundable, got {december['net_tax_due']:.2f}")


if __name__ == "__main__":
    unittest.main()
