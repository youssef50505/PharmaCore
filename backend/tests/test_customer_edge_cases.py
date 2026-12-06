"""Customers, edge and negative cases: duplicate phones in other spellings, oversize values, stale edits,
concurrent payments, cross-branch payments, role limits and customers that carry debt."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custedge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerEdgeCases(unittest.TestCase):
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

    def make(self, phone, **extra):
        body = {"name_en": "Edge Customer", "phone": phone, "address": "Cairo", **extra}
        return self.c.post("/api/customers", headers=self.h, json=body)

    def set_debt(self, cid, amount):
        db = SessionLocal()
        try:
            db.get(Customer, cid).debt_balance = amount
            db.commit()
        finally:
            db.close()

    def test_duplicate_phone_in_another_spelling_is_refused_on_create(self):
        self.assertEqual(self.make("01011110001").status_code, 200)
        for spelling in ("0101 111 0001", "010-1111-0001", "٠١٠١١١١٠٠٠١", "+20 101 111 0001", "00201011110001", "+201011110001"):
            r = self.make(spelling)
            self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), f"{spelling}: {r.text}")

    def test_update_to_a_phone_another_customer_has_is_a_clean_400_not_a_500(self):
        self.make("01011110002")
        cid = self.make("01011110003").json()["id"]
        for phone in ("01011110002", "٠١٠١١١١٠٠٠٢", "0101 111 0002"):
            r = self.c.put(f"/api/customers/{cid}", headers=self.h, json={"phone": phone})
            self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), f"{phone}: {r.text}")

    def test_saving_a_customer_with_its_own_phone_is_fine(self):
        cid = self.make("01011110004").json()["id"]
        r = self.c.put(f"/api/customers/{cid}", headers=self.h, json={"phone": "0101 111 0004", "notes": "x"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_oversize_text_is_a_400_and_never_a_500(self):
        for field, size in (("name_en", 141), ("name_ar", 141), ("email", 121), ("address", 256), ("allergies", 256), ("chronic_conditions", 256)):
            r = self.make(f"0102{self.n:07d}", **{field: "x" * size})
            type(self).n += 1
            self.assertLess(r.status_code, 500, f"{field}: {r.text}")
            self.assertIn(r.status_code, (400, 422), f"{field}: {r.text}")

    def test_huge_or_bad_debt_values_are_refused(self):
        cid = self.make("01011110005").json()["id"]
        for bad in (-1, 1e30, float("1e999")):
            try:
                r = self.c.put(f"/api/customers/{cid}", headers=self.h, json={"debt_balance": bad})
            except ValueError:
                continue  # the client itself cannot encode it
            self.assertIn(r.status_code, (400, 422), f"{bad}: {r.text}")

    def test_stale_edit_gets_412_and_a_fresh_etag_wins(self):
        cid = self.make("01011110006").json()["id"]
        etag = next(x["etag"] for x in self.c.get("/api/customers", headers=self.h, params={"search": "01011110006"}).json())
        self.assertEqual(self.c.put(f"/api/customers/{cid}", headers={**self.h, "If-Match": etag}, json={"notes": "a"}).status_code, 200)
        r = self.c.put(f"/api/customers/{cid}", headers={**self.h, "If-Match": etag}, json={"notes": "b"})
        self.assertEqual((r.status_code, r.json().get("code")), (412, "customer_changed_elsewhere"), r.text)

    def test_unknown_customer_everywhere_is_404(self):
        self.assertEqual(self.c.put("/api/customers/999999", headers=self.h, json={"notes": "x"}).status_code, 404)
        self.assertEqual(self.c.get("/api/customers/999999/statement", headers=self.h).status_code, 404)
        self.assertEqual(self.c.get("/api/customers/999999/payments", headers=self.h).status_code, 404)
        r = self.c.post("/api/customers/999999/payments", headers=self.h, json={"amount": 1, "method": "card", "branch_id": 1})
        self.assertEqual(r.status_code, 404, r.text)

    def test_payment_amount_edges(self):
        cid = self.make("01011110007").json()["id"]
        self.set_debt(cid, 100)
        pay = lambda a: self.c.post(f"/api/customers/{cid}/payments", headers=self.h, json={"amount": a, "method": "card", "branch_id": 1})  # noqa: E731
        for bad in (0, -5, 1_000_001):
            self.assertEqual(pay(bad).status_code, 422, bad)
        self.assertEqual(pay(100.01).json().get("code"), "payment_exceeds_debt")
        r = pay(0.004)  # rounds to 0.00: must not create a zero payment
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(pay(33.333).status_code, 200)
        db = SessionLocal()
        try:
            self.assertEqual(round(float(db.get(Customer, cid).debt_balance), 2), 66.67)
        finally:
            db.close()

    def test_two_payments_at_once_never_overdraw_the_debt(self):
        cid = self.make("01011110008").json()["id"]
        self.set_debt(cid, 100)
        codes = []

        def go():
            r = self.c.post(f"/api/customers/{cid}/payments", headers=self.h, json={"amount": 70, "method": "card", "branch_id": 1})
            codes.append(r.status_code)

        ts = [threading.Thread(target=go) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(codes), [200, 400, 400, 400], codes)
        db = SessionLocal()
        try:
            self.assertEqual(round(float(db.get(Customer, cid).debt_balance), 2), 30.0)
        finally:
            db.close()

    def test_payment_for_a_branch_that_does_not_exist_is_refused(self):
        cid = self.make("01011110009").json()["id"]
        self.set_debt(cid, 50)
        r = self.c.post(f"/api/customers/{cid}/payments", headers=self.h, json={"amount": 5, "method": "card", "branch_id": 99999})
        self.assertEqual(r.status_code, 404, r.text)

    def test_blank_address_and_name_with_only_spaces_are_refused(self):
        self.assertEqual(self.make("01011110010", address="   ").status_code, 400)
        r = self.make("01011110011", name_en="   ")
        self.assertEqual(r.json().get("code"), "customer_name_required")

    def test_search_survives_odd_input(self):
        for q in ("%", "_", "\\", "'; DROP TABLE customers;--", "x" * 500, "#", "#99999999999999999999"):
            r = self.c.get("/api/customers", headers=self.h, params={"search": q})
            self.assertEqual(r.status_code, 200, f"{q[:20]}: {r.text[:200]}")

    def test_statement_with_from_after_to_is_refused(self):
        cid = self.make("01011110012").json()["id"]
        r = self.c.get(f"/api/customers/{cid}/statement", headers=self.h, params={"from": "2026-12-01", "to": "2026-01-01"})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "date_range_invalid"), r.text)
        self.assertEqual(self.c.get(f"/api/customers/{cid}/statement", headers=self.h, params={"from": "2026-01-01", "to": "2026-12-01"}).status_code, 200)

    def test_paging_edges(self):
        for params, want in (({"limit": 0}, 422), ({"limit": 10**6}, 422), ({"offset": -1}, 422), ({"offset": 10**9}, 200)):
            self.assertEqual(self.c.get("/api/customers", headers=self.h, params=params).status_code, want, params)


if __name__ == "__main__":
    unittest.main()
