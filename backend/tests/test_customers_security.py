"""Customers and patients: who may read, write and see personal or clinical data, per role.

TC-CS-01 delivery role lists customers without debt, loyalty, spend, email or clinical fields
TC-CS-02 delivery role cannot edit a customer
TC-CS-03 delivery role cannot read insurance policies (member numbers)
TC-CS-04 assistant (cashier) sees no clinical data and cannot overwrite it on update
TC-CS-05 assistant cannot change a debt balance; pharmacist can
TC-CS-06 delivery cannot read purchases, payments or statement, and cannot take a payment
TC-CS-07 no token is rejected on every customer route
TC-CS-08 unknown fields in a create body are ignored (no mass assignment of debt or loyalty)
TC-CS-10 editing a customer to another customer's phone is a clear 400, not a vague 409
TC-CS-09 staff roles still read policies and edit customers (no regression)
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custsec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SENSITIVE = ("debt_balance", "loyalty_points", "total_spent", "total_orders", "email", "allergies", "chronic_conditions", "notes")


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class CustomerSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for name, role in (("drv", "delivery"), ("ast", "assistant"), ("pha", "pharmacist")):
                db.add(User(username=name, full_name_en=name, full_name_ar=name, password_hash=hash_password("pw12345678"),
                            role=role, branch_id=1, is_active=True))
            cust = Customer(name_en="Secret Patient", name_ar="", phone="01099900001", address="5 Nile St", email="p@example.com",
                            allergies="penicillin", chronic_conditions="diabetes", notes="private note", debt_balance=120.0, loyalty_points=7)
            db.add(cust)
            db.commit()
            cls.cid = cust.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.drv = login(cls.c, "drv", "pw12345678")
        cls.ast = login(cls.c, "ast", "pw12345678")
        cls.pha = login(cls.c, "pha", "pw12345678")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_01_delivery_list_is_redacted(self):
        r = self.c.get("/api/customers", headers=self.drv)
        self.assertEqual(r.status_code, 200, r.text)
        row = next(x for x in r.json() if x["id"] == self.cid)
        self.assertEqual(row["name_en"], "Secret Patient")
        self.assertEqual(row["phone"], "01099900001")
        self.assertEqual(row["address"], "5 Nile St")
        for k in SENSITIVE:
            self.assertNotIn(k, row, k)

    def test_02_delivery_cannot_edit_customer(self):
        r = self.c.put(f"/api/customers/{self.cid}", headers=self.drv, json={"phone": "01000000000"})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.c.post("/api/customers", headers=self.drv, json={"name_en": "x", "phone": "01011111111", "address": "abc"}).status_code, 403)

    def test_03_delivery_cannot_read_policies(self):
        self.assertEqual(self.c.get(f"/api/customers/{self.cid}/policies", headers=self.drv).status_code, 403)

    def test_04_assistant_clinical_hidden_and_not_writable(self):
        row = next(x for x in self.c.get("/api/customers", headers=self.ast).json() if x["id"] == self.cid)
        self.assertNotEqual(row["allergies"], "penicillin")
        self.assertNotEqual(row["chronic_conditions"], "diabetes")
        self.assertEqual(row["notes"], "")
        r = self.c.post("/api/customers", headers=self.ast, json={"name_en": "New", "phone": "01022222222", "address": "abc", "allergies": "latex", "notes": "n"})
        self.assertEqual(r.status_code, 200, r.text)
        self.c.put(f"/api/customers/{self.cid}", headers=self.ast, json={"allergies": "none"})
        adm = next(x for x in self.c.get("/api/customers", headers=self.admin).json() if x["id"] == self.cid)
        self.assertEqual(adm["allergies"], "penicillin")

    def test_05_debt_edit_roles(self):
        r = self.c.put(f"/api/customers/{self.cid}", headers=self.ast, json={"debt_balance": 0})
        self.assertEqual(r.status_code, 403, r.text)
        r = self.c.put(f"/api/customers/{self.cid}", headers=self.pha, json={"debt_balance": 120})
        self.assertEqual(r.status_code, 200, r.text)

    def test_06_delivery_cannot_read_money_routes(self):
        for path in ("purchases", "payments", "statement"):
            self.assertEqual(self.c.get(f"/api/customers/{self.cid}/{path}", headers=self.drv).status_code, 403, path)
        r = self.c.post(f"/api/customers/{self.cid}/payments", headers=self.drv, json={"amount": 5, "method": "card", "branch_id": 1})
        self.assertEqual(r.status_code, 403, r.text)

    def test_07_no_token(self):
        for method, path in (("get", "/api/customers"), ("post", "/api/customers"), ("put", f"/api/customers/{self.cid}"),
                             ("get", f"/api/customers/{self.cid}/purchases"), ("get", f"/api/customers/{self.cid}/statement"),
                             ("get", f"/api/customers/{self.cid}/payments"), ("post", f"/api/customers/{self.cid}/payments"),
                             ("get", f"/api/customers/{self.cid}/policies"), ("get", "/api/drivers")):
            self.assertIn(getattr(self.c, method)(path).status_code, (401, 403), path)

    def test_08_mass_assignment_ignored(self):
        r = self.c.post("/api/customers", headers=self.ast, json={"name_en": "Mass", "phone": "01033333333", "address": "abc",
                                                                "debt_balance": 500, "loyalty_points": 999})
        self.assertIn(r.status_code, (200, 422), r.text)
        if r.status_code == 200:
            self.assertEqual(r.json()["debt_balance"], 0)
            self.assertEqual(r.json()["loyalty_points"], 0)

    def test_09_staff_roles_still_work(self):
        for h in (self.admin, self.pha, self.ast):
            self.assertEqual(self.c.get(f"/api/customers/{self.cid}/policies", headers=h).status_code, 200)
        self.assertEqual(self.c.put(f"/api/customers/{self.cid}", headers=self.ast, json={"address": "6 Nile St"}).status_code, 200)

    def test_10_update_duplicate_phone_is_clear_400(self):
        a = self.c.post("/api/customers", headers=self.admin, json={"name_en": "A", "phone": "01044444441", "address": "abc"}).json()["id"]
        b = self.c.post("/api/customers", headers=self.admin, json={"name_en": "B", "phone": "01044444442", "address": "abc"}).json()["id"]
        r = self.c.put(f"/api/customers/{b}", headers=self.admin, json={"phone": "01044444441"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "customer_phone_taken")
        self.assertEqual(self.c.put(f"/api/customers/{a}", headers=self.admin, json={"phone": "01044444441"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
