"""Customer credit limit: opt-in (NULL = unlimited), owner-only to set, enforced on credit sales,
audited. Everything else about credit sales stays exactly as before."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_credlimit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

AR = {"Accept-Language": "ar"}


def login(c, u, p):
    return {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}


def _has_arabic(s: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in s)


class CustomerCreditLimitTests(unittest.TestCase):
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
            cls.med_id = med.id
            cls.price = float(med.selling_price)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharmacist = login(cls.c, "pharmacist", "pharma123")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.admin,
                        json={"name_en": f"Limit{self.n}", "phone": f"0140000{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def set_limit(self, cust, value, headers=None, expect=200):
        rows = self.c.get("/api/customers", headers=self.admin).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        etag = next(r for r in rows if r["id"] == cust)["etag"]
        r = self.c.put(f"/api/customers/{cust}", headers={**(headers or self.admin), "If-Match": etag},
                       json={"credit_limit": value})
        self.assertEqual(r.status_code, expect, r.text)
        return r

    def row(self, cust):
        rows = self.c.get("/api/customers", headers=self.admin).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        return next(r for r in rows if r["id"] == cust)

    def credit_sale(self, cust, qty=1, paid=0, expect=200):
        r = self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "customer_id": cust, "payment_method": "credit",
                                                                "amount_paid": paid,
                                                                "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(r.status_code, expect, r.text)
        return r

    def test_limit_is_null_by_default_and_unlimited(self):
        cu = self.customer()
        self.assertIsNone(self.row(cu)["credit_limit"])
        # no limit: a big credit sale goes through exactly like before
        r = self.credit_sale(cu, qty=5)
        self.assertGreater(self.row(cu)["debt_balance"], 0.0)

    def test_owner_sets_limit_and_pharmacist_cannot(self):
        cu = self.customer()
        r = self.set_limit(cu, 100.0, headers=self.pharmacist, expect=403)
        self.assertEqual(r.json()["code"], "credit_limit_owner_only")
        self.assertTrue(_has_arabic(r.json()["detail"]))
        self.set_limit(cu, 100.0)
        self.assertEqual(self.row(cu)["credit_limit"], 100.0)

    def test_credit_sale_over_the_limit_is_refused(self):
        cu = self.customer()
        unit_total = self.credit_sale(cu, qty=1).json()["total_amount"]  # 1 unit of debt
        limit = unit_total * 1.5
        self.set_limit(cu, round(limit, 2))
        # debt is already 1 unit; one more full unit on credit would push past 1.5 units
        r = self.credit_sale(cu, qty=1, expect=400)
        self.assertEqual(r.json()["code"], "credit_limit_exceeded")
        self.assertTrue(_has_arabic(r.json()["detail"]))
        # the refused sale changed nothing
        self.assertAlmostEqual(self.row(cu)["debt_balance"], unit_total, places=2)
        # a part-paid sale that stays under the limit is fine
        r = self.credit_sale(cu, qty=1, paid=unit_total * 0.75)
        self.assertAlmostEqual(self.row(cu)["debt_balance"], unit_total * 1.25, places=2)

    def test_a_credit_sale_that_lands_exactly_on_the_limit_is_allowed(self):
        """The limit is a ceiling the debt may touch: refusing at equality makes the limit one unit smaller.

        The owner's rule (2026-12-12): a pharmacy standing at its limit must still be able to sell the last box, and
        the refusal is for going past it."""
        cu = self.customer()
        unit_total = self.credit_sale(cu, qty=1).json()["total_amount"]
        self.set_limit(cu, round(unit_total * 2, 2))
        r = self.credit_sale(cu, qty=1)  # debt lands exactly on the limit, not past it
        self.assertEqual(200, r.status_code, r.text)
        self.assertAlmostEqual(self.row(cu)["debt_balance"], unit_total * 2, places=2)

    def test_cash_sale_is_never_limited(self):
        cu = self.customer()
        self.set_limit(cu, 1.0)  # tiny limit; cash never touches debt
        r = self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "customer_id": cu, "payment_method": "cash",
                                                                "amount_paid": self.price * 3,
                                                                "items": [{"medicine_id": self.med_id, "quantity": 3}]})
        self.assertEqual(r.status_code, 200, r.text)

    def test_clearing_the_limit_restores_unlimited(self):
        cu = self.customer()
        self.set_limit(cu, 1.0)
        r = self.credit_sale(cu, qty=1, expect=400)
        self.assertEqual(r.json()["code"], "credit_limit_exceeded")
        self.set_limit(cu, None)  # owner clears it
        self.assertIsNone(self.row(cu)["credit_limit"])
        self.credit_sale(cu, qty=1)

    def test_limit_change_is_audited(self):
        cu = self.customer()
        self.set_limit(cu, 250.0)
        db = SessionLocal()
        try:
            row = (db.query(AuditLog)
                   .filter(AuditLog.entity_type == "customer", AuditLog.entity_id == str(cu),
                           AuditLog.action == "CUSTOMER_UPDATED")
                   .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(row)
            self.assertIn("Credit limit changed: unlimited -> 250.00 EGP", row.details)
            self.assertEqual(row.severity, "warning")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
