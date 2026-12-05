"""What a parked cart comes back to when the world moved while it waited.

A cart is parked with the customer, the insurance and the payment method it had at the time. Any of them can be gone
by the time it is resumed: the policy cancelled, the company stopped, the customer deactivated, the credit limit no
longer covering the bill. Every such change has to be named on the resume - in Arabic and English - and the till has
to acknowledge it before it can submit, so a pharmacist who misses a toast cannot charge an insured patient the full
price by accident. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_heldnotices_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'hn.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.models.insurance import CustomerPolicy, InsuranceCompany  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class HeldResumeNotices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharmacist", "pharma123")
        reg = cls.c.post("/api/registers", headers=cls.admin, json={"branch_id": 1, "name": "Till HN"}).json()["id"]
        r = cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "register_id": reg, "opening_cash": 500})
        assert r.status_code == 200, r.text
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self, credit_limit=None, pct=100, with_policy=True):
        type(self).n += 1
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": f"NoteCo{self.n}", "name_ar": f"شركة{self.n}", "default_coverage_pct": pct}).json()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": f"NoteCust{self.n}", "phone": f"0129999{self.n:04d}", "address": "3 Nile St"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": "M1", "coverage_pct": pct}).json() if with_policy else None
        if credit_limit is not None:
            db = SessionLocal()
            try:
                c = db.get(Customer, cu["id"])
                c.credit_limit = float(credit_limit)
                db.commit()
            finally:
                db.close()
        return co, cu, pol

    def hold(self, cu, pol, payment_method="cash", qty=1):
        body = {"branch_id": 1, "payment_method": payment_method, "amount_paid": 0, "customer_id": cu["id"],
                "items": [{"medicine_id": self.med_id, "quantity": qty, "unit": "box", "unit_price": float(self.price)}]}
        if pol is not None:
            body["insurance_policy_id"] = pol["id"]
        r = self.c.post("/api/held-invoices", headers=self.pharm, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def resume(self, held_id):
        r = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.pharm)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def codes(self, body):
        return [n["code"] for n in body.get("notices") or []]

    def test_a_cancelled_policy_comes_back_at_full_price_and_says_so(self):
        co, cu, pol = self.mk()
        hid = self.hold(cu, pol)
        db = SessionLocal()
        try:
            db.get(CustomerPolicy, pol["id"]).is_active = False
            db.commit()
        finally:
            db.close()
        body = self.resume(hid)
        self.assertIn("held_insurance_inactive", self.codes(body))
        self.assertIsNone(body["sale_payload"]["insurance_policy_id"], "the sale must not ask for a dead policy")
        self.assertTrue(body["needs_ack"], "the till has to acknowledge the full price before it can submit")
        notice = [n for n in body["notices"] if n["code"] == "held_insurance_inactive"][0]
        self.assertIn("بالسعر الكامل", notice["message_ar"])
        self.assertIn("full price", notice["message_en"])
        self.assertGreater(Decimal(str(body["estimate"]["customer_share"])), Decimal("0"))
        sale = self.c.post("/api/sales", headers=self.pharm, json=body["sale_payload"])
        self.assertEqual(sale.status_code, 200, sale.text)
        self.assertEqual(Decimal(str(sale.json()["total_amount"])), self.price)

    def test_a_stopped_company_is_the_same_notice(self):
        co, cu, pol = self.mk()
        hid = self.hold(cu, pol)
        db = SessionLocal()
        try:
            db.get(InsuranceCompany, co["id"]).is_active = False
            db.commit()
        finally:
            db.close()
        body = self.resume(hid)
        self.assertIn("held_insurance_inactive", self.codes(body))
        self.assertIsNone(body["sale_payload"]["insurance_policy_id"])
        self.assertTrue(body["needs_ack"])

    def test_a_deactivated_customer_is_named_and_acknowledged(self):
        co, cu, pol = self.mk()
        hid = self.hold(cu, pol)
        db = SessionLocal()
        try:
            db.get(Customer, cu["id"]).is_active = False
            db.commit()
        finally:
            db.close()
        body = self.resume(hid)
        self.assertIn("held_customer_inactive", self.codes(body))
        self.assertTrue(body["needs_ack"])
        self.assertEqual(body["sale_payload"]["customer_id"], cu["id"], "the cart keeps its customer; the till decides")
        notice = [n for n in body["notices"] if n["code"] == "held_customer_inactive"][0]
        self.assertIn("موقوف", notice["message_ar"])
        self.assertIn("deactivated", notice["message_en"])

    def test_a_credit_cart_over_the_limit_is_named_with_the_figures(self):
        co, cu, pol = self.mk(credit_limit=Decimal("100"), with_policy=False)
        hid = self.hold(cu, None, payment_method="credit")
        db = SessionLocal()
        try:
            c = db.get(Customer, cu["id"])
            c.debt_balance = 90
            db.commit()
        finally:
            db.close()
        body = self.resume(hid)
        self.assertIn("held_credit_limit_exceeded", self.codes(body))
        self.assertTrue(body["needs_ack"])
        notice = [n for n in body["notices"] if n["code"] == "held_credit_limit_exceeded"][0]
        self.assertIn("100", notice["message_en"], "the limit is in the sentence")
        self.assertIn("90", notice["message_en"], "the debt is in the sentence")
        # and the sale still refuses the credit it cannot carry
        sale = self.c.post("/api/sales", headers=self.pharm, json=body["sale_payload"])
        self.assertEqual(sale.status_code, 400, sale.text)
        self.assertEqual(sale.json()["code"], "credit_limit_exceeded")

    def test_a_cart_nothing_happened_to_carries_no_notice(self):
        co, cu, pol = self.mk()
        hid = self.hold(cu, pol)
        body = self.resume(hid)
        self.assertEqual(self.codes(body), [])
        self.assertFalse(body["needs_ack"])


if __name__ == "__main__":
    unittest.main()
