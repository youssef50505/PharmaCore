"""What a company still owes after its claim came back: a returned fully insured sale, and a claim that was paid
and then returned. The company must not be billed for goods that are back on the shelf, and a refund of money it
already paid must not be swallowed while the same company is asked to pay another claim."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_credit_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ins.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class InsuranceReversalCreditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            db.add(User(username="cash1", full_name_en="c", full_name_ar="c", password_hash=hash_password("pw12345678"),
                        role="assistant", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self, pct=80, limit=None):
        type(self).n += 1
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": f"Co{self.n}", "default_coverage_pct": 0})
        self.assertEqual(co.status_code, 200, co.text)
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"Cust{self.n}", "phone": f"0120001{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        pol = self.c.post(f"/api/customers/{cu.json()['id']}/policies", headers=self.admin,
                          json={"company_id": co.json()["id"], "member_no": f"M{self.n}", "coverage_pct": pct, "per_invoice_limit": limit})
        self.assertEqual(pol.status_code, 200, pol.text)
        return co.json()["id"], cu.json()["id"], pol.json()["id"]

    def sell(self, cust, pol, qty=1, paid=100000):
        return self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cust, "payment_method": "cash", "amount_paid": paid, "insurance_policy_id": pol,
            "items": [{"medicine_id": self.med_id, "quantity": qty}]})

    def sale_row(self, sale_id):
        data = self.c.get("/api/sales", headers=self.admin).json()
        return next(x for x in (data if isinstance(data, list) else data["items"]) if x["id"] == sale_id)

    def return_all(self, sale_id, qty=1):
        item = self.sale_row(sale_id)["items"][0]
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.admin,
                           json={"items": [{"sale_item_id": item["id"], "quantity": qty}], "reason": "returned"})

    def settle(self, co, amount):
        return self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin, json={"amount": amount})

    def totals(self, co):
        return self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin).json()["totals"]

    def test_a_return_of_a_fully_insured_sale_takes_the_claim_back(self):
        co, cu, pol = self.mk(pct=100)
        s = self.sell(cu, pol, paid=0).json()
        share = s["insurance"]["company_share"]
        self.assertGreater(share, 0)
        self.assertAlmostEqual(self.totals(co)["outstanding"], share, places=2)
        r = self.return_all(s["id"])
        self.assertEqual(r.status_code, 200, r.text)
        t = self.totals(co)
        self.assertAlmostEqual(t["reversed"], share, places=2)
        self.assertAlmostEqual(t["outstanding"], 0, places=2)

    def test_a_settled_claim_that_came_back_cannot_be_collected_again(self):
        co, cu, pol = self.mk(pct=80)
        a = self.sell(cu, pol).json()
        share = a["insurance"]["company_share"]
        self.assertEqual(self.settle(co, share).status_code, 200)
        self.assertAlmostEqual(self.totals(co)["outstanding"], 0, places=2)
        self.assertEqual(self.return_all(a["id"]).status_code, 200)
        t = self.totals(co)
        self.assertAlmostEqual(t["reversed"], share, places=2)
        self.assertAlmostEqual(t["outstanding"], -share, places=2)  # the company paid for goods we took back
        b = self.sell(cu, pol).json()
        self.assertAlmostEqual(b["insurance"]["company_share"], share, places=2)
        self.assertAlmostEqual(self.totals(co)["outstanding"], 0, places=2)  # net: neither side owes the other
        again = self.settle(co, share)
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual(again.json().get("code"), "settlement_exceeds_outstanding")
        self.assertEqual(self.settle(co, 0.01).status_code, 400)

    def test_net_owed_is_still_collected_when_the_credit_does_not_cover_the_whole_claim(self):
        co, cu, pol = self.mk(pct=80)
        a = self.sell(cu, pol).json()
        share = a["insurance"]["company_share"]
        self.assertEqual(self.settle(co, share).status_code, 200)
        self.assertEqual(self.return_all(a["id"]).status_code, 200)
        b = self.sell(cu, pol, qty=2).json()
        big = b["insurance"]["company_share"]
        net = round(big - share, 2)
        self.assertGreater(net, 0)
        too_much = self.settle(co, round(net + 1, 2))
        self.assertEqual(too_much.status_code, 400, too_much.text)
        ok = self.settle(co, net)
        self.assertEqual(ok.status_code, 200, ok.text)
        t = self.totals(co)
        self.assertAlmostEqual(t["outstanding"], 0, places=2)
        self.assertAlmostEqual(t["settled"], round(share + net, 2), places=2)
