"""#1713: a customer created with a credit limit keeps it, on the create path and in a migration import.

`CustomerCreate` had no `credit_limit` while `CustomerUpdate` did, so `POST /api/customers` answered 200 with
`credit_limit: null` and the next credit sale passed on unlimited credit. The limit is the owner's to set on this path
too, exactly as on the update path.
"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_credcreate_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BRANCH = 1
LATE = clock.today().replace(year=clock.today().year + 1).isoformat()
LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}


def _has_arabic(s: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in s)


class CustomerCreateCreditLimitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id = med.id
            cls.price = float(med.selling_price)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (role, r.text)
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"],
                          json={"branch_id": BRANCH, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def create(self, credit_limit=None, headers=None, phone=None):
        type(self).n += 1
        body = {"name_en": f"Limit Create {self.n}", "phone": phone or f"0157000{self.n:04d}",
                "address": "3 Credit Street"}
        if credit_limit is not None:
            body["credit_limit"] = credit_limit
        r = self.c.post("/api/customers", headers=headers or self.h["admin"], json=body)
        return r

    def row(self, customer_id):
        rows = self.c.get("/api/customers", headers=self.h["admin"]).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        return next(r for r in rows if r["id"] == customer_id)

    def credit_sale(self, customer_id, qty=1):
        return self.c.post("/api/sales", headers=self.h["admin"],
                           json={"branch_id": BRANCH, "customer_id": customer_id, "payment_method": "credit",
                                 "amount_paid": 0, "items": [{"medicine_id": self.med_id, "quantity": qty}]})

    def test_a_created_customer_keeps_the_limit_and_the_sale_is_refused(self):
        r = self.create(credit_limit=50.0)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["credit_limit"], 50.0, "the create call stores the limit it was given")
        cust = body["id"]
        self.assertEqual(self.row(cust)["credit_limit"], 50.0)
        with SessionLocal() as db:
            self.assertEqual(float(db.get(Customer, cust).credit_limit), 50.0)

        # the limit is real: a sale past it is refused, in both languages, with the limit and the debt named
        sale = self.credit_sale(cust)
        self.assertEqual(sale.status_code, 400, sale.text)
        self.assertEqual(sale.json()["code"], "credit_limit_exceeded")
        self.assertTrue(_has_arabic(sale.json()["detail"]))
        self.assertIn("50.00", sale.json()["detail"])

    def test_no_limit_is_still_unlimited(self):
        r = self.create()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["credit_limit"])
        self.assertEqual(self.credit_sale(r.json()["id"]).status_code, 200)

    def test_only_the_owner_may_set_a_limit_on_create(self):
        r = self.create(credit_limit=50.0, headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "credit_limit_owner_only")
        self.assertTrue(_has_arabic(r.json()["detail"]))
        # and nothing was created: the call did not half-apply
        rows = self.c.get("/api/customers", headers=self.h["admin"]).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        self.assertFalse(any(r["name_en"] == f"Limit Create {self.n}" for r in rows))

    def test_a_negative_limit_is_refused_by_the_model(self):
        self.assertEqual(self.create(credit_limit=-1).status_code, 422)

    def _csv(self, credit_limit: str, phone: str = "01090001122") -> bytes:
        text = ("name_en,name_ar,phone,address,credit_limit\n"
                f"Import Limit,حد الائتمان,{phone},9 Import Street,{credit_limit}\n")
        return text.encode("utf-8-sig")

    def _import(self, data: bytes, headers):
        preview = self.c.post("/api/contacts/import/customers/preview", headers=headers,
                              files={"file": ("customers.csv", data, "text/csv")})
        self.assertEqual(preview.status_code, 200, preview.text)
        sha = preview.json()["file_sha256"]
        applied = self.c.post("/api/contacts/import/customers/apply", headers=headers,
                              files={"file": ("customers.csv", data, "text/csv")},
                              data={"expected_sha256": sha})
        return preview.json(), applied

    def test_the_import_carries_the_limit_for_the_owner(self):
        data = self._csv("75")
        preview, applied = self._import(data, self.h["admin"])
        self.assertEqual(preview["counts"]["create"], 1, preview)
        self.assertEqual(applied.status_code, 200, applied.text)
        with SessionLocal() as db:
            cust = db.query(Customer).filter(Customer.phone_key.like("%01090001122%")).one()
            self.assertEqual(float(cust.credit_limit), 75.0)

    def test_the_import_refuses_a_limit_for_a_pharmacist_and_says_why(self):
        data = self._csv("75", phone="01090003344")
        preview, applied = self._import(data, self.h["pharmacist"])
        self.assertEqual(preview["counts"]["create"], 0, preview)
        self.assertEqual(preview["counts"]["error"], 1, preview)
        item = preview["items"][0]
        self.assertTrue(_has_arabic(item["message_ar"]))
        self.assertIn("owner", item["message_en"].lower())
        self.assertEqual(applied.status_code, 409, applied.text)  # nothing to apply
        with SessionLocal() as db:
            self.assertIsNone(db.query(Customer).filter(Customer.phone_key.like("%01090003344%")).first())


if __name__ == "__main__":
    unittest.main()
