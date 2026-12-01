"""POS security matrix: role gates, discount caps, branch isolation, unpaid-sale and injection probes (TC-POS-SEC-01..)."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_possec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'possec.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, Medicine, MedicineBatch, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PW = "pw12345678"


class PosSecurityMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            b2 = Branch(name_en="B2", name_ar="B2", code="B2")
            db.add(b2)
            db.commit()
            cls.b2 = b2.id
            for name, role, br in (("assist", "assistant", 1), ("pharm", "pharmacist", 1), ("deliv", "delivery", 1),
                                   ("pharm_b2", "pharmacist", b2.id), ("cashier_old", "cashier", 1)):
                db.add(User(username=name, full_name_en=name, full_name_ar=name, password_hash=sec.hash_password(PW),
                            role=role, branch_id=br, salary=1.0, is_active=True))
            med = Medicine(name_en="Sec Med", name_ar="دواء", barcode="SEC-1", purchase_price=5.0, selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="X", quantity=500, purchase_price=5.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            cust = Customer(name_en="C", name_ar="ع", phone="01000000077")
            db.add(cust)
            db.commit()
            cls.med, cls.cust = med.id, cust.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for u, p in (("admin", "admin123"), *[(n, PW) for n in ("assist", "pharm", "deliv", "pharm_b2", "cashier_old")]):
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (u, r.text)
            cls.h[u] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, who="admin", **over):
        body = {"branch_id": 1, "items": [{"medicine_id": self.med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        return self.c.post("/api/sales", headers=self.h[who], json=body)

    def test_01_anonymous_and_garbage_tokens_are_refused(self):
        for path, method in (("/api/sales", "get"), ("/api/sales", "post"), ("/api/sales/1/refund", "post"), ("/api/returns", "get"),
                             ("/api/sales/1/receipt/pdf", "get")):
            r = getattr(self.c, method)(path)
            self.assertIn(r.status_code, (401, 403), (path, r.status_code))
            r = getattr(self.c, method)(path, headers={"Authorization": "Bearer not.a.token"})
            self.assertIn(r.status_code, (401, 403), (path, r.status_code))

    def test_02_delivery_role_cannot_sell_refund_or_return(self):
        h = self.h["deliv"]
        self.assertEqual(self.sale("deliv").status_code, 403)
        self.assertEqual(self.c.post("/api/sales/1/refund", headers=h).status_code, 403)
        self.assertEqual(self.c.get("/api/returns", headers=h).status_code, 403)
        self.assertEqual(self.c.get("/api/sales", headers=h).status_code, 403)

    def test_03_assistant_discount_cap_is_ten_percent_combined(self):
        self.assertEqual(self.sale("assist", discount_amount=10).status_code, 200)
        self.assertEqual(self.sale("assist", discount_amount=10.01).status_code, 403)
        r = self.sale("assist", items=[{"medicine_id": self.med, "quantity": 1, "discount_amount": 6}], discount_amount=5)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.sale("cashier_old", discount_amount=11).status_code, 403)

    def test_04_pharmacist_cap_is_twenty_percent_and_owner_is_free(self):
        self.assertEqual(self.sale("pharm", discount_amount=20).status_code, 200)
        self.assertEqual(self.sale("pharm", discount_amount=20.5).status_code, 403)
        self.assertEqual(self.sale("admin", discount_amount=50).status_code, 200)
        self.assertEqual(self.sale("admin", discount_amount=100.01).status_code, 400)

    def test_05_negative_or_nan_numbers_are_refused(self):
        for over in ({"discount_amount": -1}, {"amount_paid": -5}, {"items": [{"medicine_id": self.med, "quantity": -1}]},
                     {"items": [{"medicine_id": self.med, "quantity": 1, "discount_amount": -3}]}, {"tax_rate": -10},
                     {"redeem_loyalty_points": -5}):
            self.assertEqual(self.sale("admin", **over).status_code, 422, over)

    def test_06_cross_branch_staff_cannot_sell_refund_or_read(self):
        self.assertEqual(self.sale("pharm_b2").status_code, 403)
        ok = self.sale("admin")
        self.assertEqual(ok.status_code, 200, ok.text)
        sid = ok.json()["id"]
        self.assertEqual(self.c.post(f"/api/sales/{sid}/refund", headers=self.h["pharm_b2"]).status_code, 404)
        self.assertEqual(self.c.get(f"/api/sales/{sid}/receipt/pdf", headers=self.h["pharm_b2"]).status_code, 404)
        r = self.c.get("/api/sales", headers=self.h["pharm_b2"], params={"branch_id": 1})
        if r.status_code == 200:
            rows = r.json() if isinstance(r.json(), list) else r.json().get("items", r.json())
            self.assertFalse([s for s in rows if s.get("branch_id") == 1], "branch 2 staff listed branch 1 invoices")

    def test_07_unpaid_cash_sale_is_refused(self):
        r = self.sale("assist", amount_paid=0)
        self.assertGreaterEqual(r.status_code, 400, "a cash sale with nothing paid must not be accepted: " + r.text)

    def test_08_injection_in_list_filters_is_inert(self):
        for status in ("completed' OR '1'='1", "'; DROP TABLE sales;--"):
            r = self.c.get("/api/sales", headers=self.h["admin"], params={"status": status})
            self.assertIn(r.status_code, (200, 400, 422))
        db = SessionLocal()
        try:
            self.assertGreaterEqual(db.query(Sale).count(), 0)
        finally:
            db.close()

    def test_09_idempotency_key_is_not_a_cross_user_read(self):
        ok = self.sale("admin", idempotency_key="sec-key-1")
        self.assertEqual(ok.status_code, 200, ok.text)
        r = self.sale("pharm", idempotency_key="sec-key-1")
        self.assertNotEqual(r.status_code, 200, "another user replaying a key must not get the owner's invoice")
        self.assertNotIn("sale_number", r.text.lower() if r.status_code == 200 else "")

    def test_10_loyalty_cannot_be_redeemed_beyond_balance(self):
        r = self.sale("admin", customer_id=self.cust, redeem_loyalty_points=999999)
        self.assertIn(r.status_code, (400, 403, 409, 422), r.text)

    def test_11_assistant_cannot_change_refund_price(self):
        body = {"branch_id": 1, "refund_method": "cash", "reason": "x",
                "items": [{"medicine_id": self.med, "quantity": 1, "unit_price": 9999}]}
        r = self.c.post("/api/returns", headers=self.h["assist"], json=body)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("refund_price_forbidden", r.text)


if __name__ == "__main__":
    unittest.main()
