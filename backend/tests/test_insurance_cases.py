"""Insurance accounts page API: test-case matrix TC-INS-01..24 (validation, 404s, roles, filters, policy lifecycle).

Complements test_insurance_accounts.py (split, returns, settlements) and test_insurance_edges.py (rounding, concurrency)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inscases_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'inscases.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class InsuranceCaseMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            db.add(User(username="cash2", full_name_en="c", full_name_ar="c", password_hash=hash_password("pw12345678"),
                        role="assistant", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.cashier = login(cls.c, "cash2", "pw12345678")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # helpers
    def company(self, **kw):
        type(self).n += 1
        body = {"name_en": f"CaseCo{self.n}", "default_coverage_pct": 50, **kw}
        r = self.c.post("/api/insurance/companies", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"CaseCust{self.n}", "phone": f"0110000{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def policy(self, cust, co, **kw):
        return self.c.post(f"/api/customers/{cust}/policies", headers=self.admin, json={"company_id": co, **kw})

    def sell(self, cust, pol):
        return self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "customer_id": cust, "payment_method": "cash", "amount_paid": 100000,
                                                                   "insurance_policy_id": pol, "items": [{"medicine_id": self.med_id, "quantity": 1}]})

    def stmt(self, co, **params):
        return self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin, params=params)

    def settle(self, co, headers=None, **body):
        return self.c.post(f"/api/insurance/companies/{co}/settlements", headers=headers or self.admin, json=body)

    # TC-INS-01..08 companies
    def test_01_unknown_company_statement_is_404(self):
        r = self.stmt(999999)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "insurance_company_not_found"))

    def test_02_unknown_company_update_is_404(self):
        r = self.c.put("/api/insurance/companies/999999", headers=self.admin, json={"name_en": "Ghost"})
        self.assertEqual((r.status_code, r.json()["code"]), (404, "insurance_company_not_found"))

    def test_03_renaming_to_another_companys_name_is_409_but_keeping_your_own_is_fine(self):
        a, b = self.company(), self.company()
        clash = self.c.put(f"/api/insurance/companies/{b['id']}", headers=self.admin, json={"name_en": a["name_en"]})
        self.assertEqual((clash.status_code, clash.json()["code"]), (409, "insurance_company_exists"))
        same = self.c.put(f"/api/insurance/companies/{b['id']}", headers=self.admin, json={"name_en": b["name_en"], "default_coverage_pct": 70})
        self.assertEqual(same.status_code, 200, same.text)
        self.assertEqual(same.json()["default_coverage_pct"], 70.0)

    def test_04_company_name_is_trimmed_before_the_duplicate_check(self):
        a = self.company()
        r = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": f"  {a['name_en']}  "})
        self.assertEqual(r.status_code, 409)

    def test_05_company_validation_refuses_bad_input(self):
        bad = [{"name_en": ""}, {"name_en": "X", "default_coverage_pct": 100.01}, {"name_en": "X", "default_coverage_pct": -1},
               {"name_en": "X", "name_ar": "ع" * 141}]
        for body in bad:
            self.assertEqual(self.c.post("/api/insurance/companies", headers=self.admin, json=body).status_code, 422, body)
        r = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": "BadKind", "kind": "charity"})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "insurance_kind_invalid"))

    def test_06_coverage_boundaries_zero_and_hundred_are_accepted(self):
        for pct in (0, 100):
            self.assertEqual(self.company(default_coverage_pct=pct)["default_coverage_pct"], float(pct))

    def test_07_inactive_companies_are_hidden_from_the_default_list_only(self):
        co = self.company()
        off = self.c.put(f"/api/insurance/companies/{co['id']}", headers=self.admin, json={"name_en": co["name_en"], "is_active": False})
        self.assertEqual(off.status_code, 200)
        default = [x["id"] for x in self.c.get("/api/insurance/companies", headers=self.admin).json()]
        everything = [x["id"] for x in self.c.get("/api/insurance/companies", headers=self.admin, params={"include_inactive": "true"}).json()]
        self.assertNotIn(co["id"], default)
        self.assertIn(co["id"], everything)

    def test_08_a_cashier_cannot_edit_a_company_or_settle(self):
        co = self.company()
        self.assertEqual(self.c.put(f"/api/insurance/companies/{co['id']}", headers=self.cashier, json={"name_en": "Hacked"}).status_code, 403)
        self.assertEqual(self.settle(co["id"], headers=self.cashier, amount=1).status_code, 403)

    # TC-INS-09..14 statement
    def test_09_statement_rejects_bad_dates_with_a_clean_400(self):
        co = self.company()["id"]
        for params in ({"from": "01/12/2026"}, {"to": "tomorrow"}, {"from": "2026-13-40"}):
            r = self.stmt(co, **params)
            self.assertEqual((r.status_code, r.json()["code"]), (400, "date_invalid"), params)

    def test_10_statement_date_window_includes_today_and_excludes_other_days(self):
        co = self.company(default_coverage_pct=100)["id"]
        cust = self.customer()
        pol = self.policy(cust, co).json()["id"]
        self.assertEqual(self.sell(cust, pol).status_code, 200)
        today = clock.today()
        day = lambda d: (today + timedelta(days=d)).isoformat()  # noqa: E731
        self.assertEqual(len(self.stmt(co, **{"from": today.isoformat(), "to": today.isoformat()}).json()["lines"]), 1)
        self.assertEqual(len(self.stmt(co, **{"from": day(1)}).json()["lines"]), 0)
        self.assertEqual(len(self.stmt(co, **{"to": day(-1)}).json()["lines"]), 0)

    def test_11_a_company_with_no_claims_has_an_empty_zero_statement(self):
        st = self.stmt(self.company()["id"]).json()
        self.assertEqual(st["lines"], [])
        self.assertEqual(st["settlements"], [])
        self.assertEqual(st["totals"], {"opening": 0.0, "claimed": 0.0, "reversed": 0.0, "settled": 0.0,
                                          "closing": 0.0, "outstanding": 0.0})

    def test_12_a_statement_only_shows_its_own_companys_claims(self):
        co1 = self.company(default_coverage_pct=100)["id"]
        co2 = self.company(default_coverage_pct=100)["id"]
        cust = self.customer()
        self.assertEqual(self.sell(cust, self.policy(cust, co1).json()["id"]).status_code, 200)
        self.assertEqual(len(self.stmt(co1).json()["lines"]), 1)
        self.assertEqual(self.stmt(co2).json()["lines"], [])

    # TC-INS-13..17 settlements
    def test_13_settlement_amount_must_be_positive_and_finite(self):
        co = self.company()["id"]
        for amount in (0, -5, 100_000_001):
            self.assertEqual(self.settle(co, amount=amount).status_code, 422, amount)

    def test_14_settlement_on_a_company_with_nothing_owed_is_refused(self):
        r = self.settle(self.company()["id"], amount=1)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "settlement_exceeds_outstanding"))

    def test_15_settlement_on_an_unknown_company_is_404(self):
        r = self.settle(999999, amount=1)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "insurance_company_not_found"))

    def test_16_settling_exactly_what_is_owed_clears_it_and_a_blank_method_defaults_to_bank(self):
        co = self.company(default_coverage_pct=100)["id"]
        cust = self.customer()
        share = self.sell(cust, self.policy(cust, co).json()["id"]).json()["insurance"]["company_share"]
        r = self.settle(co, amount=share, method="  ", reference="  R1  ")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["method"], r.json()["reference"]), ("bank", "R1"))
        st = self.stmt(co).json()
        self.assertEqual(st["totals"]["outstanding"], 0.0)
        self.assertEqual(self.settle(co, amount=0.01).json()["code"], "settlement_exceeds_outstanding")

    # TC-INS-17..24 policies
    def test_17_policy_for_an_unknown_company_or_customer_is_404(self):
        cust = self.customer()
        r = self.policy(cust, 999999)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "insurance_company_not_found"))
        co = self.company()["id"]
        r = self.c.post("/api/customers/999999/policies", headers=self.admin, json={"company_id": co})
        self.assertEqual((r.status_code, r.json()["code"]), (404, "customer_not_found"))

    def test_18_policy_dates_must_be_real_and_in_order(self):
        cust, co = self.customer(), self.company()["id"]
        r = self.policy(cust, co, valid_from="2026-06-01", valid_to="2026-05-31")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "policy_dates_invalid"))
        r = self.policy(cust, co, valid_to="31-12-2026")
        self.assertEqual((r.status_code, r.json()["code"]), (400, "date_invalid"))

    def test_19_policy_numeric_limits_are_validated(self):
        cust, co = self.customer(), self.company()["id"]
        for body in ({"coverage_pct": 101}, {"coverage_pct": -1}, {"per_invoice_limit": -1}, {"per_invoice_limit": 1_000_001}):
            self.assertEqual(self.policy(cust, co, **body).status_code, 422, body)

    def test_20_updating_an_unknown_policy_is_404_and_a_cashier_cannot_update(self):
        r = self.c.put("/api/policies/999999", headers=self.admin, json={"company_id": self.company()["id"]})
        self.assertEqual((r.status_code, r.json()["code"]), (404, "policy_not_found"))
        cust, co = self.customer(), self.company()["id"]
        pol = self.policy(cust, co).json()["id"]
        self.assertEqual(self.c.put(f"/api/policies/{pol}", headers=self.cashier, json={"company_id": co}).status_code, 403)

    def test_21_a_policy_that_has_not_started_yet_cannot_be_sold_on(self):
        cust, co = self.customer(), self.company()["id"]
        start = (clock.today() + timedelta(days=3)).isoformat()
        pol = self.policy(cust, co, valid_from=start).json()["id"]
        self.assertEqual(self.sell(cust, pol).json()["code"], "policy_expired")

    def test_22_a_deactivated_policy_cannot_be_sold_on(self):
        cust, co = self.customer(), self.company()["id"]
        pol = self.policy(cust, co).json()["id"]
        off = self.c.put(f"/api/policies/{pol}", headers=self.admin, json={"company_id": co, "is_active": False})
        self.assertEqual(off.status_code, 200, off.text)
        self.assertEqual(self.sell(cust, pol).json()["code"], "policy_inactive")

    def test_23_a_deactivated_company_blocks_new_insured_sales_on_its_policies(self):
        co = self.company()
        cust = self.customer()
        pol = self.policy(cust, co["id"]).json()["id"]
        self.c.put(f"/api/insurance/companies/{co['id']}", headers=self.admin, json={"name_en": co["name_en"], "is_active": False})
        self.assertEqual(self.sell(cust, pol).json()["code"], "policy_inactive")

    def test_24_policy_member_number_is_trimmed_and_listed_for_the_customer(self):
        cust, co = self.customer(), self.company()["id"]
        self.policy(cust, co, member_no="  AB-12  ")
        rows = self.c.get(f"/api/customers/{cust}/policies", headers=self.admin).json()
        self.assertEqual([r["member_no"] for r in rows], ["AB-12"])


if __name__ == "__main__":
    unittest.main()
