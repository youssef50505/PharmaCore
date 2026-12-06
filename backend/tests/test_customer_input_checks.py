"""Customers: names and phones are checked on create and update, purchase history is closed to the delivery role."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custinput_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custinput.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerInputTests(unittest.TestCase):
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
        for role, (u, p) in {"admin": ("admin", "admin123"), "assistant": ("assistant", "assist123"), "delivery": ("delivery", "deliver123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def make(self, phone, name="Test Customer"):
        return self.c.post("/api/customers", headers=self.h["admin"], json={"name_en": name, "phone": phone, "address": "Cairo"})

    def test_blank_name_and_letters_in_phone_are_refused_on_create(self):
        r = self.make("01055550001", name="   ")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "customer_name_required"), r.text)
        r = self.make("abcdef")
        self.assertEqual((r.status_code, r.json().get("code")), (400, "customer_phone_invalid"), r.text)

    def test_phone_is_stored_trimmed_and_the_duplicate_check_sees_it(self):
        r = self.make(" 01055550002 ")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["phone"], "01055550002")
        # A number already on file is a warning the pharmacist decides on, not a refusal: 409 with the code
        # the panel branches on, naming the customer who has it.
        dup = self.make("01055550002")
        self.assertEqual((dup.status_code, dup.json().get("code")), (409, "customer_phone_shared"), dup.text)
        self.assertIn(r.json()["name_en"], dup.json()["detail"])
        # and it still goes in when the pharmacist says it is the same line
        allowed = self.c.post("/api/customers", headers=self.h["admin"],
                              json={"name_en": "Same Line", "phone": "01055550002", "address": "Cairo",
                                    "allow_shared_phone": True})
        self.assertEqual(allowed.status_code, 200, allowed.text)

    def test_update_checks_name_and_phone(self):
        cid = self.make("01055550003").json()["id"]
        r = self.c.put(f"/api/customers/{cid}", headers=self.h["admin"], json={"name_en": "  "})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "customer_name_required"), r.text)
        r = self.c.put(f"/api/customers/{cid}", headers=self.h["admin"], json={"phone": "not a phone"})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "customer_phone_invalid"), r.text)
        r = self.c.put(f"/api/customers/{cid}", headers=self.h["admin"], json={"phone": " ٠١٠٥٥٥٥٠٠٠٣ "})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["phone"], "٠١٠٥٥٥٥٠٠٠٣")

    def test_purchase_history_roles_and_unknown_customer(self):
        cid = self.make("01055550004").json()["id"]
        self.assertEqual(self.c.get(f"/api/customers/{cid}/purchases", headers=self.h["delivery"]).status_code, 403)
        self.assertEqual(self.c.get(f"/api/customers/{cid}/purchases", headers=self.h["assistant"]).status_code, 200)
        self.assertEqual(self.c.get("/api/customers/999999/purchases", headers=self.h["admin"]).status_code, 404)

    def test_delivery_cannot_list_customers(self):
        # The customers page is closed to the delivery role; the list carries phones, debts and totals.
        r = self.c.get("/api/customers", headers=self.h["delivery"])
        self.assertEqual((r.status_code, r.json().get("code")), (403, "customer_list_forbidden"), r.text)
        self.assertEqual(self.c.get("/api/customers", headers=self.h["assistant"]).status_code, 200)

    def test_delivery_cannot_update_customers(self):
        cid = self.make("01055550010").json()["id"]
        r = self.c.put(f"/api/customers/{cid}", headers=self.h["delivery"], json={"name_en": "Changed"})
        self.assertEqual((r.status_code, r.json().get("code")), (403, "customer_update_forbidden"), r.text)
        r = self.c.put(f"/api/customers/{cid}", headers=self.h["assistant"], json={"name_en": "Changed"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_delivery_cannot_sync_drivers(self):
        r = self.c.post("/api/drivers/sync", headers=self.h["delivery"])
        self.assertEqual((r.status_code, r.json().get("code")), (403, "driver_forbidden"), r.text)
        self.assertEqual(self.c.post("/api/drivers/sync", headers=self.h["admin"]).status_code, 200)
        # the POS screen calls it on load, so the cashier keeps access
        self.assertEqual(self.c.post("/api/drivers/sync", headers=self.h["cashier"]).status_code, 200)

    def test_delivery_cannot_create_customers_but_the_assistant_can(self):
        body = {"name_en": "By Role", "phone": "01055550009", "address": "Cairo"}
        r = self.c.post("/api/customers", headers=self.h["delivery"], json=body)
        self.assertEqual((r.status_code, r.json().get("code")), (403, "customer_create_forbidden"), r.text)
        self.assertEqual(self.c.post("/api/customers", headers=self.h["assistant"], json=body).status_code, 200)


if __name__ == "__main__":
    unittest.main()
