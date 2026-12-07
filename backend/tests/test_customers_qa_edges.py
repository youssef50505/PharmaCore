"""QA test cases for the Customers page API: update rules, uniqueness, role limits, payment input edges, ETag, search paging."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custqa_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'qa.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class CustomersQaEdges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            for u, role in (("drv", "delivery"), ("cash", "cashier")):
                db.add(User(username=u, full_name_en=u, full_name_ar=u, password_hash=hash_password("pw12345678"), role=role, branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.drv = login(cls.c, "drv", "pw12345678")
        cls.cash = login(cls.c, "cash", "pw12345678")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self, **kw):
        type(self).n += 1
        body = {"name_en": f"Qa{self.n}", "phone": f"0140000{self.n:04d}", "address": "1 Nile St", **kw}
        r = self.c.post("/api/customers", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # TC-CUST-01
    def test_update_to_an_existing_phone_is_a_clean_400_not_a_500(self):
        a, b = self.mk(), self.mk()
        r = self.c.put(f"/api/customers/{b['id']}", headers=self.admin, json={"phone": a["phone"]})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "customer_phone_shared")

    # TC-CUST-02
    def test_saving_own_phone_unchanged_is_fine(self):
        a = self.mk()
        r = self.c.put(f"/api/customers/{a['id']}", headers=self.admin, json={"phone": a["phone"], "address": "x"})
        self.assertEqual(r.status_code, 200, r.text)

    # TC-CUST-03
    def test_negative_debt_edit_is_rejected(self):
        a = self.mk()
        r = self.c.put(f"/api/customers/{a['id']}", headers=self.admin, json={"debt_balance": -5})
        self.assertIn(r.status_code, (400, 422), r.text)

    # TC-CUST-04
    def test_payment_amount_must_be_positive(self):
        a = self.mk()
        with SessionLocal() as db:  # the card cannot carry a balance by hand any more; the row can
            db.get(Customer, a["id"]).debt_balance = 50
            db.commit()
        for amt in (0, -1):
            r = self.c.post(f"/api/customers/{a['id']}/payments", headers=self.admin, json={"amount": amt, "method": "card", "branch_id": 1})
            self.assertIn(r.status_code, (400, 422), r.text)

    # TC-CUST-05
    def test_cashier_cannot_change_debt_and_clinical_fields_are_not_written(self):
        a = self.mk(allergies="penicillin")
        r = self.c.put(f"/api/customers/{a['id']}", headers=self.cash, json={"debt_balance": 1})
        self.assertEqual(r.status_code, 403)
        self.c.put(f"/api/customers/{a['id']}", headers=self.cash, json={"allergies": "none", "address": "new"})
        rows = self.c.get("/api/customers", headers=self.admin, params={"search": a["phone"]}).json()
        self.assertEqual(rows[0]["allergies"], "penicillin")
        self.assertEqual(rows[0]["address"], "new")

    # TC-CUST-06
    def test_delivery_role_gets_403_on_the_customer_list_and_no_history_or_payments(self):
        a = self.mk(allergies="latex", notes="secret")
        r = self.c.get("/api/customers", headers=self.drv, params={"search": a["phone"]})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "customer_list_forbidden")
        self.assertEqual(self.c.get(f"/api/customers/{a['id']}/purchases", headers=self.drv).status_code, 403)
        self.assertEqual(self.c.get(f"/api/customers/{a['id']}/payments", headers=self.drv).status_code, 403)
        self.assertEqual(self.c.post("/api/customers", headers=self.drv, json={"name_en": "x", "phone": "01999999", "address": "ab"}).status_code, 403)

    # TC-CUST-07
    def test_stale_etag_gives_412_and_fresh_etag_passes(self):
        a = self.mk()
        row = self.c.get("/api/customers", headers=self.admin, params={"search": a["phone"]}).json()[0]
        ok = self.c.put(f"/api/customers/{a['id']}", headers={**self.admin, "If-Match": row["etag"]}, json={"address": "one"})
        self.assertEqual(ok.status_code, 200, ok.text)
        stale = self.c.put(f"/api/customers/{a['id']}", headers={**self.admin, "If-Match": row["etag"]}, json={"address": "two"})
        self.assertEqual(stale.status_code, 412)

    # TC-CUST-08
    def test_recent_customers_lists_newest_buyers_first_and_hides_others(self):
        """The POS recent-customers strip: distinct customers ordered by their newest completed sale, light shape, role-gated."""
        a = self.mk()
        b = self.mk()
        db = SessionLocal()
        try:
            med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        for cust in (a, b):
            r = self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "customer_id": cust["id"], "payment_method": "cash",
                                                                    "items": [{"medicine_id": med_id, "quantity": 1}], "amount_paid": 9999})
            self.assertEqual(r.status_code, 200, r.text)
        # b bought last, but a second, newer sale for a puts a on top
        r = self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "customer_id": a["id"], "payment_method": "cash",
                                                                "items": [{"medicine_id": med_id, "quantity": 1}], "amount_paid": 9999})
        self.assertEqual(r.status_code, 200, r.text)
        recent = self.c.get("/api/customers/recent", headers=self.admin)
        self.assertEqual(recent.status_code, 200, recent.text)
        ids = [c["id"] for c in recent.json()]
        self.assertEqual(ids[0], a["id"], "the newest buyer leads the strip")
        self.assertLess(ids.index(a["id"]), ids.index(b["id"]))
        self.assertEqual(ids.count(a["id"]), 1, "a customer appears once even with several sales")
        for row in recent.json():
            self.assertEqual(set(row.keys()), {"id", "code", "name_en", "name_ar", "phone", "address"})
        self.assertEqual(self.c.get("/api/customers/recent", headers=self.drv).status_code, 403)

    def test_purchase_history_items_carry_medicine_id_unit_and_price(self):
        """Repeat-last-purchase on the POS maps history lines back to sellable stock, so each line needs the medicine id and sold unit."""
        cust = self.mk()
        db = SessionLocal()
        try:
            med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        r = self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "customer_id": cust["id"], "payment_method": "cash",
                                                                "items": [{"medicine_id": med_id, "quantity": 2}], "amount_paid": 9999})
        self.assertEqual(r.status_code, 200, r.text)
        hist = self.c.get(f"/api/customers/{cust['id']}/purchases", headers=self.admin).json()
        self.assertTrue(hist, "a completed sale shows in the history")
        item = hist[0]["items"][0]
        self.assertEqual(item["medicine_id"], med_id)
        self.assertIn(item["unit"], ("box", "tablet"))
        self.assertGreater(item["unit_price"], 0)

    def test_unknown_customer_404s(self):
        for path in ("payments", "statement", "purchases"):
            self.assertEqual(self.c.get(f"/api/customers/999999/{path}", headers=self.admin).status_code, 404, path)
        self.assertEqual(self.c.put("/api/customers/999999", headers=self.admin, json={"address": "x"}).status_code, 404)

    # TC-CUST-09
    def test_validation_blank_name_bad_phone_and_paging_bounds(self):
        self.assertEqual(self.c.post("/api/customers", headers=self.admin, json={"name_en": "  ", "phone": "01555555", "address": "ab"}).status_code, 400)
        self.assertEqual(self.c.post("/api/customers", headers=self.admin, json={"name_en": "A", "phone": "abcdef", "address": "ab"}).json()["code"], "customer_phone_invalid")
        self.assertEqual(self.c.get("/api/customers", headers=self.admin, params={"limit": 0}).status_code, 422)
        self.assertEqual(self.c.get("/api/customers", headers=self.admin, params={"offset": -1}).status_code, 422)

    # TC-CUST-11
    def test_loyalty_points_follow_payments_exactly(self):
        a = self.mk()
        with SessionLocal() as db:  # the card cannot carry a balance by hand any more; the row can
            db.get(Customer, a["id"]).debt_balance = 100
            db.commit()
        r = self.c.post(f"/api/customers/{a['id']}/payments", headers=self.admin, json={"amount": 19.99, "method": "card", "branch_id": 1}).json()
        self.assertEqual(r["loyalty_points_earned"], 0)
        r = self.c.post(f"/api/customers/{a['id']}/payments", headers=self.admin, json={"amount": 40, "method": "card", "branch_id": 1}).json()
        self.assertEqual(r["loyalty_points_earned"], 2)
        self.assertAlmostEqual(r["debt_balance"], 40.01, places=2)


if __name__ == "__main__":
    unittest.main()
