"""The owner's return limit covers the whole return, not only the cash that leaves the drawer (#2041).

The limit compared the drawer leg alone: the refund minus the insurer's part minus the part that cancels a
customer's debt. So a credit return of 268.00 that paid 68.00 out of the drawer and cancelled 200.00 of debt ran
immediately under a pharmacist's account with the limit at 200.00 - the biggest number in the transaction, the
debt written off, was never measured. When such a return did wait, the owner was shown only the drawer figure, so
he signed 68.00 without seeing the 200.00 that went with it.

The rule now: the limit is on the return's whole value, and the cash is a second check. The owner is shown the
three figures - the return's value, the cash out of the drawer, and the debt it cancels.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retvalue_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, ReturnApprovalRequest, SaleReturn, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LIMIT = 200.0
PRICE = 268.0
DOWN = 68.0


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReturnLimitCoversTheWholeReturnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            med.selling_price = PRICE
            cls.med_id = med.id
            cheap = db.query(Medicine).filter(Medicine.id != med.id, Medicine.requires_prescription == False,  # noqa: E712
                                              Medicine.controlled_class == "").first()
            cheap.selling_price = 100.0
            cls.cheap_id = cheap.id
            db.add(User(username="pharm2", full_name_en="P2", full_name_ar="ص2", password_hash=hash_password("pw12345678"),
                        role="pharmacist", branch_id=1, is_active=True))
            db.commit()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharm2", "pw12345678")
        opened = cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "opening_cash": 20000})
        assert opened.status_code == 200, opened.text
        assert cls.c.put("/api/settings", headers=cls.admin,
                         json={"settings": {"cash_out_approval_threshold": str(int(LIMIT))}}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.admin,
                        json={"name_en": f"Credit {self.n}", "phone": f"0121000{self.n:04d}", "address": "4 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def credit_sale(self, down=DOWN):
        """268.00 on credit with 68.00 paid at the till: 200.00 of debt, 68.00 out of the drawer if it is returned."""
        cid = self.customer()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cid, "payment_method": "credit", "amount_paid": down,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertAlmostEqual(sale["total_amount"], PRICE, places=2)
        return cid, sale

    def cash_sale(self, price):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": price,
            "items": [{"medicine_id": self.cheap_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ret(self, headers, sale):
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=headers,
                           json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "qc"})

    def debt(self, cid):
        with SessionLocal() as db:
            return round(float(db.query(Customer).filter(Customer.id == cid).first().debt_balance or 0), 2)

    def returns_of(self, sale):
        with SessionLocal() as db:
            return db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).count()

    def test_a_credit_return_above_the_limit_waits_for_the_owner(self):
        """268.00 of value with 68.00 of cash is above a 200.00 limit, and the 200.00 of debt stays where it is."""
        cid, sale = self.credit_sale()
        self.assertEqual(self.debt(cid), round(PRICE - DOWN, 2))

        r = self.ret(self.pharm, sale)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"), f"268.00 of value is above a 200.00 limit: {r.json()}")
        self.assertEqual(r.json()["refund_value"], PRICE, "the return's whole value")
        self.assertEqual(r.json()["total"], DOWN, "the cash that would leave the drawer")
        self.assertEqual(r.json()["debt_cancelled"], round(PRICE - DOWN, 2), "the debt it would cancel")

        self.assertEqual(self.debt(cid), round(PRICE - DOWN, 2), "nothing is written off before the owner decides")
        self.assertEqual(self.returns_of(sale), 0, "nothing leaves the drawer before the owner decides")

    def test_the_owner_is_shown_the_value_the_cash_and_the_debt(self):
        cid, sale = self.credit_sale()
        pending = self.ret(self.pharm, sale).json()
        rows = self.c.get("/api/return-approval-requests?status=pending", headers=self.admin).json()
        row = next(r for r in rows if r["id"] == pending["request_id"])
        self.assertEqual(row["refund_value"], PRICE)
        self.assertEqual(row["cash_out"], DOWN)
        self.assertEqual(row["debt_cancelled"], round(PRICE - DOWN, 2))
        self.assertEqual(row["total"], DOWN, "the amount the drawer pays keeps its own field")

    def test_the_owner_approving_it_writes_off_the_debt_once(self):
        cid, sale = self.credit_sale()
        pending = self.ret(self.pharm, sale).json()
        done = self.c.post(f"/api/return-approval-requests/{pending['request_id']}/approve", headers=self.admin, json={})
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(self.returns_of(sale), 1)
        self.assertEqual(self.debt(cid), 0.0, "the 200.00 of debt is written off by the approval, once")
        again = self.c.post(f"/api/return-approval-requests/{pending['request_id']}/approve", headers=self.admin, json={})
        self.assertEqual(again.status_code, 400, again.text)

    def test_a_return_below_the_limit_still_runs_without_a_request(self):
        """The healthy case: 100.00 of cash under a 200.00 limit goes straight through."""
        sale = self.cash_sale(100.0)
        r = self.ret(self.pharm, sale)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json().get("pending"), f"100.00 is under the 200.00 limit: {r.json()}")
        self.assertEqual(self.returns_of(sale), 1)


if __name__ == "__main__":
    unittest.main()
