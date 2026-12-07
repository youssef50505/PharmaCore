"""One active insurance policy per customer and company (issue #1448, the policies row).

A sale splits the invoice by the policy it was given, so two active policies with the same company let the till bill
the same customer under either coverage with no rule saying which is right. The second card has to be an edit of the
first, or the first has to be switched off. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_onepolicy_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'onepolicy.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import CustomerPolicy  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class OneActivePolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/customers", headers=cls.h,
                       json={"name_en": "Insured Person", "name_ar": "عميل تأمين", "address": "1 Test Street",
                             "phone": "01001234567"})
        assert r.status_code == 200, r.text
        cls.cid = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def company(self, name):
        r = self.c.post("/api/insurance/companies", headers=self.h,
                        json={"name_en": name, "name_ar": name, "kind": "insurer", "default_coverage_pct": 80})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def policy(self, company_id, active=True, coverage=80, headers=None):
        return self.c.post(f"/api/customers/{self.cid}/policies", headers=headers or self.h,
                           json={"company_id": company_id, "member_no": "M-1", "coverage_pct": coverage,
                                 "is_active": active})

    def test_a_second_active_policy_with_the_same_company_is_refused(self):
        cid = self.company("One Policy Insurer")
        first = self.policy(cid)
        self.assertEqual(first.status_code, 200, first.text)
        second = self.policy(cid, coverage=50)
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(second.json()["code"], "policy_already_active")
        self.assertIn(f"policy #{first.json()['id']}", second.json()["detail"])  # names the one to edit
        with SessionLocal() as db:
            self.assertEqual(db.query(CustomerPolicy).filter(CustomerPolicy.customer_id == self.cid,
                                                             CustomerPolicy.company_id == cid).count(), 1)

    def test_the_refusal_reads_in_arabic_when_the_app_asks_for_it(self):
        cid = self.company("Arabic Policy Insurer")
        self.assertEqual(self.policy(cid).status_code, 200)
        r = self.policy(cid, headers={**self.h, "X-UI-Lang": "ar"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("وثيقة نشطة بالفعل مع الشركة دي", r.json()["detail"])

    def test_switching_the_first_off_lets_a_second_one_in(self):
        cid = self.company("Switch Policy Insurer")
        first = self.policy(cid).json()
        off = self.c.put(f"/api/policies/{first['id']}", headers=self.h,
                         json={"company_id": cid, "member_no": "M-1", "coverage_pct": 80, "is_active": False})
        self.assertEqual(off.status_code, 200, off.text)
        second = self.policy(cid)
        self.assertEqual(second.status_code, 200, second.text)
        # and the first cannot be switched back on while the second is active: that is the same duplicate
        back = self.c.put(f"/api/policies/{first['id']}", headers=self.h,
                          json={"company_id": cid, "member_no": "M-1", "coverage_pct": 80, "is_active": True})
        self.assertEqual(back.status_code, 409, back.text)
        self.assertEqual(back.json()["code"], "policy_already_active")
        self.assertIn(f"policy #{second.json()['id']}", back.json()["detail"])

    def test_a_second_policy_with_a_different_company_is_allowed(self):
        a, b = self.company("Company A Insurer"), self.company("Company B Insurer")
        self.assertEqual(self.policy(a).status_code, 200)
        self.assertEqual(self.policy(b).status_code, 200)  # a person can carry two companies' cover


if __name__ == "__main__":
    unittest.main()
