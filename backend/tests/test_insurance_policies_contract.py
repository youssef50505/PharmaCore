"""GET /api/customers/{id}/policies - the read contract of a customer's insurance policies.

Cases TC-INS-POL-01..05. An unknown customer is a 404 (not an empty list that reads as "no insurance"), an empty
list still means "this customer has none", the payload carries every field the customer screen renders, and the
404 never preempts the role gate, so it cannot be used to probe which customer ids exist.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_pol_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins_pol.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

POLICY_FIELDS = {"id", "customer_id", "company_id", "company_name_en", "company_name_ar", "member_no", "coverage_pct",
                 "per_invoice_limit", "valid_from", "valid_to", "is_active"}


class InsurancePoliciesContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.add(User(username="cash2", full_name_en="c", full_name_ar="c", password_hash=hash_password("pw12345678"),
                        role="assistant", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for user, pw in (("admin", "admin123"), ("cash2", "pw12345678"), ("delivery", "deliver123")):
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pw})
            cls.h[user] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def customer(self):
        type(self).n += 1
        n = self.n
        r = self.c.post("/api/customers", headers=self.h["admin"],
                        json={"name_en": f"Pol Cust {n}", "phone": f"0170000{n:04d}", "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def company(self, pct=80):
        type(self).n += 1
        r = self.c.post("/api/insurance/companies", headers=self.h["admin"],
                        json={"name_en": f"Pol Co {self.n}", "name_ar": f"شركة {self.n}", "default_coverage_pct": pct})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def policy(self, customer_id, company_id, **extra):
        body = {"company_id": company_id, "member_no": f"M{customer_id}", "coverage_pct": 75, "per_invoice_limit": 500,
                "valid_from": "2026-01-01", "valid_to": "2026-12-31", **extra}
        return self.c.post(f"/api/customers/{customer_id}/policies", headers=self.h["admin"], json=body)

    def test_tc_ins_pol_01_unknown_customer_is_404_not_an_empty_list(self):
        """TC-INS-POL-01: an id that does not exist answers 404 customer_not_found."""
        r = self.c.get("/api/customers/999999/policies", headers=self.h["admin"])
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "customer_not_found")
        self.assertIn("request_id", r.json(), "the error envelope stays uniform")

    def test_tc_ins_pol_02_a_real_customer_with_no_policies_is_an_empty_list(self):
        """TC-INS-POL-02: empty stays a valid answer for a customer that exists."""
        cu = self.customer()
        r = self.c.get(f"/api/customers/{cu}/policies", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), [])

    def test_tc_ins_pol_03_every_field_the_customer_screen_renders_is_present(self):
        """TC-INS-POL-03: the list carries the full policy shape, oldest policy first."""
        cu = self.customer()
        co = self.company()
        first = self.policy(cu, co)
        self.assertEqual(first.status_code, 200, first.text)
        second = self.policy(cu, self.company(60), member_no="M-2", coverage_pct=None)
        self.assertEqual(second.status_code, 200, second.text)

        r = self.c.get(f"/api/customers/{cu}/policies", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()
        self.assertEqual([row["id"] for row in rows], [first.json()["id"], second.json()["id"]])
        for row in rows:
            self.assertTrue(POLICY_FIELDS <= set(row), "a field the screen reads went missing from the contract")
            self.assertEqual(row["customer_id"], cu)
            self.assertEqual(row["company_name_ar"] != "", True, "the Arabic company name is needed for the RTL screen")
        self.assertEqual(rows[1]["coverage_pct"], None, "a blank coverage is the company default, not 0")
        self.assertEqual(rows[0]["per_invoice_limit"], 500)
        self.assertEqual(rows[0]["valid_from"], "2026-01-01")
        self.assertTrue(rows[0]["is_active"])

    def test_tc_ins_pol_04_an_allowed_role_reads_the_policies(self):
        """TC-INS-POL-04: a cashier may read policies (only managing them is owner-only)."""
        cu = self.customer()
        pol = self.policy(cu, self.company())
        self.assertEqual(pol.status_code, 200, pol.text)
        r = self.c.get(f"/api/customers/{cu}/policies", headers=self.h["cash2"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([row["id"] for row in r.json()], [pol.json()["id"]])

    def test_tc_ins_pol_05_the_404_does_not_preempt_the_role_gate(self):
        """TC-INS-POL-05: a role that cannot read policies gets 403 for an unknown id too, so ids cannot be probed."""
        r = self.c.get("/api/customers/999999/policies", headers=self.h["delivery"])
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "role_forbidden")


if __name__ == "__main__":
    unittest.main()
