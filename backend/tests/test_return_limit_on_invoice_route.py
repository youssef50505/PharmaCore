"""The owner's return limit binds a return against an invoice, not only the invoice-less one. Issue #1496.

`cash_out_approval_threshold` was checked in `create_return_invoice` (POST /api/returns) and nowhere in `create_return`
(POST /api/sales/{id}/returns), the route the counter uses with the invoice in hand: a pharmacist refunded 500.00 with
the limit at 100.00, the drawer paid it, and no approval request existed. The gate is on the return's whole value, with
the cash that leaves the drawer as a second check (#2041): the part that cancels a customer's debt and the insurer's
part do not leave the drawer, but they are money given up all the same."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retlimit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, ReturnApprovalRequest, SaleReturn, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReturnLimitOnInvoiceRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            med.selling_price = 500.0
            cls.med_id = med.id
            cheap = db.query(Medicine).filter(Medicine.id != med.id, Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            cheap.selling_price = 60.0
            cls.cheap_id = cheap.id
            db.add(User(username="pharm1", full_name_en="P", full_name_ar="ص", password_hash=hash_password("pw12345678"),
                        role="pharmacist", branch_id=1, is_active=True))
            db.commit()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharm1", "pw12345678")
        # one drawer on the branch, the pharmacist's: the owner's sales and returns go through it too
        opened = cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "opening_cash": 20000})
        assert opened.status_code == 200, opened.text
        assert cls.c.put("/api/settings", headers=cls.admin,
                         json={"settings": {"cash_out_approval_threshold": "100"}}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"C{self.n}", "phone": f"0120000{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def sell(self, qty=1, med=None, **extra):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                "items": [{"medicine_id": med or self.med_id, "quantity": qty}], **extra}
        r = self.c.post("/api/sales", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ret(self, headers, sale, qty=1):
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=headers,
                           json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": qty}], "reason": "qc"})

    def returns_of(self, sale):
        with SessionLocal() as db:
            return db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).count()

    def test_a_pharmacist_return_above_the_limit_waits_for_the_owner(self):
        sale = self.sell()
        r = self.ret(self.pharm, sale)  # 500.00 against a 100.00 limit
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"), r.json())
        self.assertEqual(r.json()["total"], 500.0)
        self.assertEqual(self.returns_of(sale), 0, "nothing leaves the drawer before the owner decides")
        with SessionLocal() as db:
            req = db.get(ReturnApprovalRequest, r.json()["request_id"])
            self.assertEqual((req.status, req.sale_id), ("pending", sale["id"]))

    def test_two_boxes_through_the_sale_route_are_held_at_their_full_2000(self):
        # the sale-scoped route takes sale_item_id lines; the limit must read the cash it would pay on that shape too
        sale = self.sell(qty=4)  # 4 x 500.00
        r = self.ret(self.pharm, sale, qty=4)  # 2,000.00 against a 100.00 limit
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"), r.json())
        self.assertEqual(r.json()["total"], 2000.0)
        self.assertEqual(self.returns_of(sale), 0)
        two = self.ret(self.pharm, self.sell(qty=2), qty=2)  # the two-box case: 1,000.00
        self.assertTrue(two.json().get("pending"), two.json())
        self.assertEqual(two.json()["total"], 1000.0)

    def test_the_owner_sees_which_invoice_a_held_return_is_on(self):
        sale = self.sell()
        pending = self.ret(self.pharm, sale).json()
        rows = self.c.get("/api/return-approval-requests?status=pending", headers=self.admin).json()
        row = next(r for r in rows if r["id"] == pending["request_id"])
        self.assertEqual((row["sale_id"], row["invoice_number"]), (sale["id"], sale["invoice_number"]))

    def test_the_owner_approving_it_pays_the_return_once(self):
        sale = self.sell()
        pending = self.ret(self.pharm, sale).json()
        done = self.c.post(f"/api/return-approval-requests/{pending['request_id']}/approve", headers=self.admin, json={})
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["status"], "approved")
        self.assertEqual(self.returns_of(sale), 1)
        again = self.c.post(f"/api/return-approval-requests/{pending['request_id']}/approve", headers=self.admin, json={})
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual(self.returns_of(sale), 1)

    def test_the_owner_refunds_above_the_limit_without_a_request(self):
        sale = self.sell()
        r = self.ret(self.admin, sale)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json().get("pending"))
        self.assertEqual(self.returns_of(sale), 1)

    def test_a_pharmacist_return_within_the_limit_is_paid_at_once(self):
        sale = self.sell(med=self.cheap_id)
        r = self.ret(self.pharm, sale)  # 60.00 against a 100.00 limit
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json().get("pending"))
        self.assertEqual(self.returns_of(sale), 1)

    def test_a_credit_return_that_only_cancels_debt_is_held_at_its_value(self):
        """500.00 of debt cancelled and 0.00 out of the drawer is still 500.00 the shop gives up (#2041)."""
        sale = self.sell(customer_id=self.customer(), payment_method="credit", amount_paid=0)
        r = self.ret(self.pharm, sale)  # 500.00 of debt cancelled, 0.00 out of the drawer, limit 100.00
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"), r.json())
        self.assertEqual(r.json()["refund_value"], 500.0)
        self.assertEqual(r.json()["total"], 0.0, "no cash leaves the drawer on this one")
        self.assertEqual(self.returns_of(sale), 0, "the debt is still owed until the owner decides")

    def test_an_insured_return_is_gated_on_its_whole_value(self):
        """A 500.00 return with 450.00 on the insurer's claim is a 500.00 return, not a 50.00 one (#2041)."""
        cust = self.customer()
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": "LimitCo", "default_coverage_pct": 0}).json()["id"]
        pol = self.c.post(f"/api/customers/{cust}/policies", headers=self.admin,
                          json={"company_id": co, "member_no": "L1", "coverage_pct": 90}).json()["id"]
        sale = self.sell(customer_id=cust, insurance_policy_id=pol)  # 500.00: the insurer owes 450.00, the customer paid 50.00
        r = self.ret(self.pharm, sale)  # 450.00 comes off the claim and only 50.00 leaves the drawer, but the return is worth 500.00
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("pending"), r.json())
        self.assertEqual(r.json()["refund_value"], 500.0)
        self.assertEqual(r.json()["total"], 50.0, "only the customer's share would leave the drawer")
        self.assertEqual(self.returns_of(sale), 0, "nothing is returned before the owner decides")

    def test_a_held_insured_return_does_not_touch_the_claim(self):
        cust = self.customer()
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": "LimitCo2", "default_coverage_pct": 0}).json()["id"]
        pol = self.c.post(f"/api/customers/{cust}/policies", headers=self.admin,
                          json={"company_id": co, "member_no": "L2", "coverage_pct": 10}).json()["id"]
        sale = self.sell(customer_id=cust, insurance_policy_id=pol)  # insurer owes 50.00, customer paid 450.00
        r = self.ret(self.pharm, sale)  # 450.00 leaves the drawer: held
        self.assertTrue(r.json().get("pending"), r.json())
        self.assertEqual(r.json()["total"], 450.0)
        from app.models import SaleClaim
        with SessionLocal() as db:
            claim = db.query(SaleClaim).filter(SaleClaim.sale_id == sale["id"]).first()
            self.assertEqual(float(claim.reversed_amount or 0), 0.0)


if __name__ == "__main__":
    unittest.main()
