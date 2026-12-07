"""The customer's debt balance is read-only on the update path.

PUT /api/customers/{id} could set `debt_balance` by hand, which is the route that produced the unreconciled
statement #1484 was about: the card moved, the ledger and the statement did not, and nothing said who moved it or
why. A correction now goes through a payment or a write-off (both leave a document and an author), and a migrated
customer's first-day figure through the one-time opening balance that has its own record.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_debtro_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Customer, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BRANCH = 1
LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "cashier": ("cashier", "cash123")}


def _has_arabic(s: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in s)


class DebtBalanceReadOnlyTests(unittest.TestCase):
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

    def customer(self, debt=0.0):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.h["admin"],
                        json={"name_en": f"Read Only {self.n}", "phone": f"0166000{self.n:04d}",
                              "address": "7 Ledger Street"})
        self.assertEqual(r.status_code, 200, r.text)
        cid = r.json()["id"]
        if debt:
            # the balance the real shop has, put there the way the shop puts it there: a credit sale
            sale = self.c.post("/api/sales", headers=self.h["admin"],
                               json={"branch_id": BRANCH, "customer_id": cid, "payment_method": "credit",
                                     "amount_paid": 0, "items": [{"medicine_id": self.med_id, "quantity": 1}]})
            self.assertEqual(sale.status_code, 200, sale.text)
        return cid

    def etag(self, customer_id):
        rows = self.c.get("/api/customers", headers=self.h["admin"]).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        return next(r for r in rows if r["id"] == customer_id)["etag"]

    def debt(self, customer_id):
        with SessionLocal() as db:
            return float(db.get(Customer, customer_id).debt_balance)

    def test_a_hand_edit_of_the_balance_is_refused_by_name(self):
        cust = self.customer(debt=1)
        before = self.debt(cust)
        self.assertGreater(before, 0)
        r = self.c.put(f"/api/customers/{cust}", headers={**self.h["admin"], "If-Match": self.etag(cust)},
                       json={"debt_balance": 0})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "debt_balance_readonly")
        self.assertTrue(_has_arabic(r.json()["detail"]))
        self.assertAlmostEqual(self.debt(cust), before, places=2, msg="the refused edit changed nothing")

    def test_a_zero_or_a_null_is_refused_too(self):
        cust = self.customer(debt=1)
        for value in (0, None):
            r = self.c.put(f"/api/customers/{cust}", headers={**self.h["admin"], "If-Match": self.etag(cust)},
                           json={"debt_balance": value})
            self.assertEqual(r.status_code, 400, f"{value}: {r.text}")
            self.assertEqual(r.json()["code"], "debt_balance_readonly")

    def test_the_refusal_holds_for_every_role_that_can_edit_a_card(self):
        cust = self.customer(debt=1)
        r = self.c.put(f"/api/customers/{cust}", headers={**self.h["pharmacist"], "If-Match": self.etag(cust)},
                       json={"debt_balance": 5})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "debt_balance_readonly")
        # a cashier never reaches the field: the role gate answers first, with the code the API already documented
        r = self.c.put(f"/api/customers/{cust}", headers={**self.h["cashier"], "If-Match": self.etag(cust)},
                       json={"debt_balance": 5})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "customer_debt_forbidden")

    def test_the_other_fields_still_save(self):
        cust = self.customer()
        r = self.c.put(f"/api/customers/{cust}", headers={**self.h["admin"], "If-Match": self.etag(cust)},
                       json={"notes": "prefers the evening", "phone": "01660009999"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["notes"], "prefers the evening")
        self.assertEqual(r.json()["phone"], "01660009999")

    def test_no_hand_edit_audit_line_is_written(self):
        cust = self.customer(debt=1)
        with SessionLocal() as db:
            before = db.query(AuditLog).filter(AuditLog.entity_type == "customer",
                                               AuditLog.entity_id == str(cust)).count()
        self.c.put(f"/api/customers/{cust}", headers={**self.h["admin"], "If-Match": self.etag(cust)},
                   json={"debt_balance": 0})
        with SessionLocal() as db:
            rows = db.query(AuditLog).filter(AuditLog.entity_type == "customer",
                                             AuditLog.entity_id == str(cust)).all()
            self.assertEqual(len(rows), before, "a refused edit writes nothing")
            self.assertFalse(any("changed by hand" in (r.details or "") for r in rows))

    def test_the_migrated_customer_still_has_its_own_one_time_opening(self):
        """The way a migrated card gets its first-day balance: its own record, its own ledger line, not the live card."""
        cust = self.customer()
        r = self.c.post("/api/ledger/opening-balances/parties", headers=self.h["admin"],
                        json={"as_of": clock.today().isoformat(), "customers": [{"id": cust, "amount": 120}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.debt(cust), 120.0, places=2)
        st = self.c.get(f"/api/customers/{cust}/statement", headers=self.h["admin"]).json()
        self.assertEqual([line["type"] for line in st["lines"]], ["opening"])
        self.assertAlmostEqual(st["unreconciled"], 0.0, places=2)

    def test_a_payment_still_moves_the_balance(self):
        cust = self.customer(debt=1)
        before = self.debt(cust)
        r = self.c.post(f"/api/customers/{cust}/payments", headers=self.h["admin"],
                        json={"amount": 1, "method": "cash", "branch_id": BRANCH})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.debt(cust), round(before - 1, 2), places=2)


if __name__ == "__main__":
    unittest.main()
