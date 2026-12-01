"""Lost-update protection on the insurance writes: ETag on every editable record, If-Match on every save.

Cases TC-INS-ETAG-01..07. Two people open the same company (or policy), both save, and the second save must not
silently overwrite the first: it carries a stale tag and gets 412. The header stays optional, so scripts and the
existing screens keep the last-write-wins behaviour they have today.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_etag_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins_etag.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InsuranceIfMatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def company(self, pct=80):
        type(self).n += 1
        r = self.c.post("/api/insurance/companies", headers=self.h,
                        json={"name_en": f"Tag Co {self.n}", "default_coverage_pct": pct})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def policy(self, customer_id, company_id, pct=70):
        r = self.c.post(f"/api/customers/{customer_id}/policies", headers=self.h,
                        json={"company_id": company_id, "member_no": "TAG-1", "coverage_pct": pct})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.h,
                        json={"name_en": f"Tag Cust {self.n}", "phone": f"0110000{self.n:04d}", "address": "12 Nile Street"})
        return r.json()["id"]

    def save_company(self, company, if_match=None, **changes):
        body = {k: company[k] for k in ("name_en", "name_ar", "kind", "phone", "contact_person",
                                        "default_coverage_pct", "notes", "is_active")}
        body.update(changes)
        headers = dict(self.h)
        if if_match is not None:
            headers["If-Match"] = if_match
        return self.c.put(f"/api/insurance/companies/{company['id']}", headers=headers, json=body)

    def test_tc_ins_etag_01_the_companies_list_carries_a_stable_tag(self):
        """TC-INS-ETAG-01: every listed company carries an etag, and reading twice gives the same one."""
        co = self.company()
        first = {c["id"]: c for c in self.c.get("/api/insurance/companies", headers=self.h).json()}
        second = {c["id"]: c for c in self.c.get("/api/insurance/companies", headers=self.h).json()}
        self.assertIn("etag", first[co["id"]], "the screen cannot send If-Match without a tag to send")
        self.assertTrue(first[co["id"]]["etag"].startswith('"'))
        self.assertEqual(first[co["id"]]["etag"], second[co["id"]]["etag"])

    def test_tc_ins_etag_02_a_save_with_the_current_tag_wins_and_moves_the_tag(self):
        """TC-INS-ETAG-02: the editor that loaded the record can save, and the tag changes with the data."""
        co = self.company()
        ok = self.save_company(co, if_match=co["etag"], default_coverage_pct=55)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["default_coverage_pct"], 55)
        self.assertNotEqual(ok.json()["etag"], co["etag"], "a changed field must move the tag")

    def test_tc_ins_etag_03_a_stale_tag_is_refused_and_changes_nothing(self):
        """TC-INS-ETAG-03: the second of two editors gets 412 insurance_company_changed_elsewhere and the first edit stands."""
        co = self.company()
        first = self.save_company(co, if_match=co["etag"], default_coverage_pct=90)
        self.assertEqual(first.status_code, 200, first.text)

        stale = self.save_company(co, if_match=co["etag"], default_coverage_pct=10)  # the tag the second editor loaded
        self.assertEqual(stale.status_code, 412, stale.text)
        self.assertEqual(stale.json()["code"], "insurance_company_changed_elsewhere")
        self.assertIn("request_id", stale.json())
        kept = {c["id"]: c for c in self.c.get("/api/insurance/companies?include_inactive=true", headers=self.h).json()}
        self.assertEqual(kept[co["id"]]["default_coverage_pct"], 90, "a refused save must not touch the record")

    def test_tc_ins_etag_04_no_header_keeps_last_write_wins(self):
        """TC-INS-ETAG-04: the header is optional, so a script or an old screen still saves."""
        co = self.company()
        self.assertEqual(self.save_company(co, default_coverage_pct=65).status_code, 200)
        self.assertEqual(self.save_company(co, default_coverage_pct=35).status_code, 200)

    def test_tc_ins_etag_05_star_matches_any_existing_company(self):
        """TC-INS-ETAG-05: If-Match: * is the documented "any version" form."""
        co = self.company()
        r = self.save_company(co, if_match="*", default_coverage_pct=40)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["default_coverage_pct"], 40)

    def test_tc_ins_etag_06_a_policy_save_is_protected_the_same_way(self):
        """TC-INS-ETAG-06: a stale tag on PUT /api/policies/{id} is 412 policy_changed_elsewhere."""
        co = self.company()
        pol = self.policy(self.customer(), co["id"])
        self.assertIn("etag", pol)
        body = {"company_id": pol["company_id"], "member_no": pol["member_no"], "coverage_pct": 60,
                "per_invoice_limit": None, "valid_from": None, "valid_to": None, "is_active": True}
        first = self.c.put(f"/api/policies/{pol['id']}", headers={**self.h, "If-Match": pol["etag"]}, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        stale = self.c.put(f"/api/policies/{pol['id']}", headers={**self.h, "If-Match": pol["etag"]},
                           json={**body, "coverage_pct": 20})
        self.assertEqual(stale.status_code, 412, stale.text)
        self.assertEqual(stale.json()["code"], "policy_changed_elsewhere")

    def test_tc_ins_etag_07_a_policy_save_without_a_tag_still_works(self):
        """TC-INS-ETAG-07: policy saves without If-Match keep working."""
        co = self.company()
        pol = self.policy(self.customer(), co["id"])
        body = {"company_id": pol["company_id"], "member_no": pol["member_no"], "coverage_pct": 45,
                "per_invoice_limit": None, "valid_from": None, "valid_to": None, "is_active": True}
        r = self.c.put(f"/api/policies/{pol['id']}", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["coverage_pct"], 45)


if __name__ == "__main__":
    unittest.main()
