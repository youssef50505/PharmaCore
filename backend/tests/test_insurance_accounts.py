"""Insurance and company accounts: coverage split, claim snapshot, returns reversal, settlements and statements."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_insurance_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'insurance.db').as_posix()}"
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


class InsuranceAccountTests(unittest.TestCase):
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
            db.add(User(username="drive1", full_name_en="d", full_name_ar="d", password_hash=hash_password("pw12345678"),
                        role="delivery", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.cashier = login(cls.c, "cash1", "pw12345678")
        cls.driver = login(cls.c, "drive1", "pw12345678")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self, pct=80, limit=None, valid_to=None, name=None, company_pct=0):
        type(self).n += 1
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": name or f"Co{self.n}", "default_coverage_pct": company_pct})
        self.assertEqual(co.status_code, 200, co.text)
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"Cust{self.n}", "phone": f"0120000{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        body = {"company_id": co.json()["id"], "member_no": f"M{self.n}", "coverage_pct": pct, "per_invoice_limit": limit, "valid_to": valid_to}
        pol = self.c.post(f"/api/customers/{cu.json()['id']}/policies", headers=self.admin, json=body)
        self.assertEqual(pol.status_code, 200, pol.text)
        return co.json()["id"], cu.json()["id"], pol.json()["id"]

    def sell(self, cust, pol, qty=2, paid=100000, method="cash", **extra):
        body = {"branch_id": 1, "customer_id": cust, "payment_method": method, "amount_paid": paid, "insurance_policy_id": pol,
                "items": [{"medicine_id": self.med_id, "quantity": qty}], **extra}
        return self.c.post("/api/sales", headers=self.admin, json=body)

    def test_only_the_owner_manages_companies_and_policies(self):
        r = self.c.post("/api/insurance/companies", headers=self.cashier, json={"name_en": "Nope"})
        self.assertEqual(r.status_code, 403)
        co, cu, pol = self.mk()
        self.assertEqual(self.c.get("/api/insurance/companies", headers=self.cashier).status_code, 200)
        self.assertEqual(self.c.get(f"/api/customers/{cu}/policies", headers=self.cashier).json()[0]["id"], pol)
        self.assertEqual(self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.cashier).status_code, 403)
        dup = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": f"Co{self.n}"})
        self.assertEqual(dup.status_code, 409)

    def test_partial_coverage_splits_the_invoice_and_freezes_the_shares(self):
        co, cu, pol = self.mk(pct=80)
        s = self.sell(cu, pol).json()
        ins = s["insurance"]
        total = Decimal(str(s["total_amount"]))
        self.assertEqual(Decimal(str(ins["company_share"])) + Decimal(str(ins["customer_share"])), total)
        self.assertEqual(Decimal(str(ins["company_share"])), (total * Decimal("0.8")).quantize(Decimal("0.01")))
        self.assertEqual(ins["outstanding"], ins["company_share"])
        # changing the policy later never moves the old invoice
        self.c.put(f"/api/policies/{pol}", headers=self.admin, json={"company_id": co, "coverage_pct": 10})
        again = self.c.get("/api/sales", headers=self.admin).json()
        row = next(x for x in (again if isinstance(again, list) else again.get("items", [])) if x["id"] == s["id"])
        self.assertEqual(row["insurance"]["company_share"], ins["company_share"])

    def test_customer_must_cover_only_their_share(self):
        co, cu, pol = self.mk(pct=50)
        total = Decimal(str(self.sell(cu, pol).json()["total_amount"]))
        short = self.sell(cu, pol, paid=float(total / 2) - 1)
        self.assertEqual(short.status_code, 400)
        self.assertEqual(short.json()["code"], "payment_insufficient")
        exact = self.sell(cu, pol, paid=float(total / 2))
        self.assertEqual(exact.status_code, 200, exact.text)

    def test_full_zero_and_capped_coverage(self):
        _, cu, pol = self.mk(pct=100)
        full = self.sell(cu, pol, paid=0).json()
        self.assertEqual(full["insurance"]["customer_share"], 0)
        self.assertEqual(full["payment_method"], "insurance")
        _, cu0, pol0 = self.mk(pct=0)
        zero = self.sell(cu0, pol0).json()
        self.assertEqual(zero["insurance"]["company_share"], 0)
        _, cuc, polc = self.mk(pct=100, limit=3)
        cap = self.sell(cuc, polc).json()
        self.assertEqual(cap["insurance"]["company_share"], 3.0)

    def test_company_default_applies_when_the_policy_has_no_percentage(self):
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": "DefaultCo", "default_coverage_pct": 25}).json()["id"]
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": "DefCust", "phone": "01255550000", "address": "12 Nile Street"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cu}/policies", headers=self.admin, json={"company_id": co}).json()["id"]
        s = self.sell(cu, pol).json()
        self.assertEqual(s["insurance"]["coverage_pct"], 25.0)

    def test_bad_policies_are_refused(self):
        _, cu, pol = self.mk()
        _, cu2, pol2 = self.mk()
        self.assertEqual(self.sell(cu, pol2).json()["code"], "policy_not_found")  # someone else's policy
        _, cue, pole = self.mk(valid_to="2000-01-01")
        self.assertEqual(self.sell(cue, pole).json()["code"], "policy_expired")
        self.assertEqual(self.sell(cu, pol, method="credit", paid=0).json()["code"], "insurance_credit_unsupported")
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "insurance_policy_id": pol, "items": [{"medicine_id": self.med_id, "quantity": 1}]}
        self.assertEqual(self.c.post("/api/sales", headers=self.admin, json=body).json()["code"], "insurance_needs_customer")

    def test_returns_reverse_the_company_share_in_proportion_and_the_drawer_only_gives_back_the_customer_part(self):
        co, cu, pol = self.mk(pct=80)
        s = self.sell(cu, pol, qty=2).json()
        item = self.c.get("/api/sales", headers=self.admin).json()
        item = next(x for x in (item if isinstance(item, list) else item["items"]) if x["id"] == s["id"])["items"][0]
        r1 = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.admin, json={"items": [{"sale_item_id": item["id"], "quantity": 1}], "reason": "x"})
        self.assertEqual(r1.status_code, 200, r1.text)
        refund = Decimal(str(r1.json()["refund_amount"]))
        claim = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin).json()["lines"][0]
        self.assertEqual(Decimal(str(claim["reversed"])), (Decimal(str(s["insurance"]["company_share"])) / 2).quantize(Decimal("0.01")))
        r2 = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.admin, json={"items": [{"sale_item_id": item["id"], "quantity": 1}], "reason": "y"})
        self.assertEqual(r2.status_code, 200, r2.text)
        claim = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin).json()["lines"][0]
        self.assertEqual(claim["reversed"], s["insurance"]["company_share"])  # all back: the company owes nothing
        self.assertEqual(claim["outstanding"], 0)
        self.assertGreater(refund, 0)

    def test_an_insured_sale_cannot_use_the_whole_invoice_refund(self):
        _, cu, pol = self.mk()
        s = self.sell(cu, pol).json()
        r = self.c.post(f"/api/sales/{s['id']}/refund", headers=self.admin)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["code"], "insured_sale_use_returns")

    def test_settlements_apply_oldest_first_and_cannot_exceed_what_is_owed(self):
        co, cu, pol = self.mk(pct=100)
        a = self.sell(cu, pol, qty=1, paid=0).json()
        b = self.sell(cu, pol, qty=1, paid=0).json()
        owed = a["insurance"]["company_share"] + b["insurance"]["company_share"]
        too_much = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin, json={"amount": owed + 1})
        self.assertEqual(too_much.json()["code"], "settlement_exceeds_outstanding")
        part = a["insurance"]["company_share"] + 0.01
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin, json={"amount": part, "reference": "TRX1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["allocations"]), 2)
        st = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin).json()
        self.assertEqual(st["lines"][0]["outstanding"], 0)
        self.assertAlmostEqual(st["totals"]["outstanding"], owed - part, places=2)
        self.assertAlmostEqual(st["totals"]["settled"], part, places=2)
        self.assertAlmostEqual(st["totals"]["claimed"], owed, places=2)

    def figures(self):
        from app.modules.pos.shift_read_model import shift_figures
        db = SessionLocal()
        try:
            return shift_figures(db, db.query(Shift).filter(Shift.status == "open").first())
        finally:
            db.close()

    def sale_row(self, sale_id):
        data = self.c.get("/api/sales", headers=self.admin).json()
        return next(x for x in (data if isinstance(data, list) else data["items"]) if x["id"] == sale_id)

    def test_drawer_cash_counts_only_what_the_customer_handed_over_and_gives_back_only_their_part(self):
        _, cu, pol = self.mk(pct=80)
        before = self.figures()
        s = self.sell(cu, pol, qty=2, paid=100000).json()  # pays with a large note; change goes back
        mid = self.figures()
        mine = s["insurance"]["customer_share"]
        self.assertAlmostEqual(mid["cash_sales"] - before["cash_sales"], mine, places=2)
        item = self.sale_row(s["id"])["items"][0]
        r = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.admin, json={"items": [{"sale_item_id": item["id"], "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        after = self.figures()
        self.assertAlmostEqual(after["cash_refunds"] - mid["cash_refunds"], mine, places=2)

    def test_policies_of_a_missing_customer_is_404(self):
        r = self.c.get("/api/customers/999999/policies", headers=self.admin)
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json().get("code"), "customer_not_found")

    def test_a_reversed_statement_range_is_refused(self):
        co, _, _ = self.mk()
        r = self.c.get(f"/api/insurance/companies/{co}/statement?from=2026-12-01&to=2026-01-01", headers=self.admin)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "date_range_invalid")
        ok = self.c.get(f"/api/insurance/companies/{co}/statement?from=2026-01-01&to=2026-12-01", headers=self.admin)
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_the_delivery_role_cannot_read_companies_or_policies(self):
        co, cu, _ = self.mk()
        self.assertEqual(self.c.get("/api/insurance/companies", headers=self.driver).status_code, 403)
        self.assertEqual(self.c.get(f"/api/customers/{cu}/policies", headers=self.driver).status_code, 403)
        self.assertEqual(self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.driver).status_code, 403)
        self.assertEqual(self.c.get("/api/insurance/companies", headers=self.cashier).status_code, 200)
        self.assertEqual(self.c.get(f"/api/customers/{cu}/policies", headers=self.cashier).status_code, 200)

    def test_receipt_pdf_still_builds_for_an_insured_sale(self):
        _, cu, pol = self.mk()
        s = self.sell(cu, pol).json()
        r = self.c.get(f"/api/sales/{s['id']}/receipt/pdf", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
