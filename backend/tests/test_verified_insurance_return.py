"""Verified rule: on an insurance replacement the patient takes his own share in cash and the claim on that invoice goes to zero."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_insurance_"))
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


class VerifiedInsuranceReturn(unittest.TestCase):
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
                                purchase_price=60, selling_price=100, min_stock=0)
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
    def test_the_patient_takes_his_share_in_cash_and_the_claim_goes_to_zero(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        status, company = self.call("POST", "/api/insurance/companies",
                                    {"name_en": "VERIFIED Insurer", "name_ar": "شركة", "default_coverage_pct": 80})
        self.assertEqual(status, 200, f"creating the insurer failed: {status} {company}")
        status, customer = self.call("POST", "/api/customers",
                                     {"name_en": "VERIFIED Patient", "name_ar": "مريض", "phone": "01000000000", "address": "st"})
        self.assertEqual(status, 200, f"creating the customer failed: {status} {customer}")
        status, policy = self.call("POST", f"/api/customers/{customer['id']}/policies",
                                   {"company_id": company["id"], "member_no": "V80", "coverage_pct": 80})
        self.assertEqual(status, 200, f"creating the policy failed: {status} {policy}")
        sale = self.sale(customer_id=customer["id"], insurance_policy_id=policy["id"], amount_paid=45.6)
        covered = sale["insurance"]
        self.assertAlmostEqual(covered["company_share"] + covered["customer_share"], sale["total_amount"], 2,
                               f"the two shares do not add up to the invoice: {covered['company_share']:.2f} + "
                               f"{covered['customer_share']:.2f} != {sale['total_amount']:.2f}")
        status, ret = self.call("POST", f"/api/sales/{sale['id']}/returns",
                                {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 2}], "reason": "replaced"})
        self.assertEqual(status, 200, f"the return failed: {status} {ret}")
        self.assertAlmostEqual(float(ret["company_part"]), float(covered["company_share"]), 2,
                               f"the claim reversed is {float(ret['company_part']):.2f}, expected the insurer's share "
                               f"{float(covered['company_share']):.2f}")
        cash_back = round(float(ret["refund_amount"]) - float(ret["company_part"]), 2)
        self.assertAlmostEqual(cash_back, float(covered["customer_share"]), 2,
                               f"the patient should take his own share {float(covered['customer_share']):.2f} in cash: "
                               f"refund {float(ret['refund_amount']):.2f} less the insurer's "
                               f"{float(ret['company_part']):.2f} is {cash_back:.2f}")
        status, statement = self.call("GET", f"/api/insurance/companies/{company['id']}/statement?from=2026-12-01&to=2026-12-31")
        self.assertEqual(status, 200, f"the insurer statement failed: {status} {statement}")
        totals = statement["totals"]
        self.assertAlmostEqual(float(totals["outstanding"]), 0.0, 2,
                               f"the insurer still shows {float(totals['outstanding']):.2f} outstanding after a full return")
        self.assertAlmostEqual(float(totals["reversed"]), float(covered["company_share"]), 2,
                               f"the statement shows {float(totals['reversed']):.2f} reversed, expected "
                               f"{float(covered['company_share']):.2f}")
        # the drawer, not just the split: the cash actually paid out is the patient's share, and the
        # insurer's share is a claim reversal that never touches the cash
        status, current = self.call("GET", "/api/shifts/current")
        self.assertEqual(status, 200, f"reading the open shift failed: {status} {current}")
        figures = (current.get("shift") or {}).get("figures") or {}
        self.assertAlmostEqual(float(figures.get("cash_refunds") or 0), float(covered["customer_share"]), 2,
                               f"the drawer paid out {float(figures.get('cash_refunds') or 0):.2f} in cash, expected "
                               f"the patient's share {float(covered['customer_share']):.2f}")
        self.assertAlmostEqual(float(figures.get("returns_insurance") or 0), float(covered["company_share"]), 2,
                               f"the return booked {float(figures.get('returns_insurance') or 0):.2f} against the insurer, "
                               f"expected {float(covered['company_share']):.2f}")
        self.assertAlmostEqual(float(figures.get("expected_cash") or 0), 0.0, 2,
                               f"the drawer opened at 0.00, took {float(covered['customer_share']):.2f} in and paid it "
                               f"back out, so it must hold 0.00; it shows {float(figures.get('expected_cash') or 0):.2f}")


if __name__ == "__main__":
    unittest.main()
