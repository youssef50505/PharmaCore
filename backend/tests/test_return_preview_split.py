"""What the counter is told a return will hand back, before the money leaves the drawer.

The return screen's preview used to be its own arithmetic, and it disagreed with the split the return records: on an
insured invoice it promised the customer the company's share of the returned line, and on a credit sale whose debt
the customer had already paid it cancelled debt that was paid instead of giving the money back. The preview is now
the same calculation the return runs, so these tests pin the two together. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retpreview_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retpreview.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Sale, SaleClaim, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReturnPreviewSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            self.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            cust = Customer(name_en="Payer", name_ar="دافع", phone="01000000088", address="12 Nile St")
            db.add(cust)
            db.commit()
            self.cust_id = cust.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    # ---- helpers ---------------------------------------------------------------------------------------------
    def insured_sale(self, coverage=80):
        co = self.c.post("/api/insurance/companies", headers=self.h, json={"name_en": "PreviewCo", "default_coverage_pct": 0})
        self.assertEqual(200, co.status_code, co.text)
        pol = self.c.post(f"/api/customers/{self.cust_id}/policies", headers=self.h,
                          json={"company_id": co.json()["id"], "member_no": "PM1", "coverage_pct": coverage})
        self.assertEqual(200, pol.status_code, pol.text)
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": self.cust_id, "payment_method": "cash", "amount_paid": 100000,
            "insurance_policy_id": pol.json()["id"], "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def credit_sale(self, qty=2):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "customer_id": self.cust_id, "payment_method": "credit", "amount_paid": 0,
            "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def pay(self, amount):
        r = self.c.post(f"/api/customers/{self.cust_id}/payments", headers=self.h,
                        json={"amount": amount, "method": "cash", "branch_id": 1})
        self.assertEqual(200, r.status_code, r.text)

    def lines(self, sale, quantity=None):
        it = sale["items"][0]
        return {"items": [{"sale_item_id": it["id"], "quantity": quantity or it["quantity"]}], "reason": "customer changed his mind"}

    def preview(self, sale, quantity=None):
        return self.c.post(f"/api/sales/{sale['id']}/return-preview", headers=self.h, json=self.lines(sale, quantity))

    def record(self, sale, quantity=None):
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json=self.lines(sale, quantity))
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    # ---- the company's share is not the customer's money ------------------------------------------------------
    def test_insured_preview_names_the_company_share_and_the_net_the_customer_gets(self):
        sale = self.insured_sale()
        got = self.preview(sale)
        self.assertEqual(200, got.status_code, got.text)
        body = got.json()
        self.assertGreater(body["company_part"], 0, "an 80% insured line must show the company's share of the refund")
        self.assertAlmostEqual(body["net_to_customer"], body["refund_amount"] - body["company_part"], places=2)

        stored = self.record(sale)  # the same return, now recorded
        self.assertAlmostEqual(body["refund_amount"], float(stored["refund_amount"]), places=2)
        self.assertAlmostEqual(body["company_part"], float(stored["company_part"]), places=2)
        self.assertAlmostEqual(body["net_to_customer"], float(stored["refund_amount"]) - float(stored["company_part"]), places=2)

    def test_preview_matches_the_recorded_split_on_a_second_partial_return(self):
        sale = self.insured_sale()
        self.record(sale, quantity=1)
        body = self.preview(sale, quantity=1).json()  # what is left, after one line already came back
        stored = self.record(sale, quantity=1)
        self.assertAlmostEqual(body["company_part"], float(stored["company_part"]), places=2)
        self.assertAlmostEqual(body["refund_amount"], float(stored["refund_amount"]), places=2)

    # ---- debt the customer already paid comes back as cash ----------------------------------------------------
    def test_credit_preview_hands_back_the_debt_the_customer_already_paid(self):
        sale = self.credit_sale()
        total = float(sale["total_amount"])
        self.pay(round(total / 2, 2))  # half the debt settled before he brings the goods back

        body = self.preview(sale).json()
        self.assertAlmostEqual(body["debt_part"], round(total / 2, 2), places=2,
                               msg="only the unpaid half cancels debt")
        self.assertAlmostEqual(body["net_to_customer"], round(total / 2, 2), places=2,
                               msg="the paid half is cash the customer gets at the window")

        stored = self.record(sale)
        self.assertAlmostEqual(body["debt_part"], float(stored["debt_part"]), places=2)
        self.assertAlmostEqual(body["net_to_customer"], float(stored["refund_amount"]) - float(stored["debt_part"]), places=2)

    # ---- a preview leaves nothing behind ----------------------------------------------------------------------
    def test_preview_writes_nothing_and_refuses_what_the_return_would_refuse(self):
        sale = self.insured_sale()
        with SessionLocal() as db:
            claim_before = float(db.query(SaleClaim).filter(SaleClaim.sale_id == sale["id"]).first().reversed_amount or 0)
        self.assertEqual(200, self.preview(sale).status_code)
        with SessionLocal() as db:
            self.assertEqual(0, db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).count(), "a preview records no return")
            self.assertAlmostEqual(claim_before, float(db.query(SaleClaim).filter(SaleClaim.sale_id == sale["id"]).first().reversed_amount or 0), places=2,
                                   msg="a preview must not reverse the claim")
            self.assertEqual("completed", db.get(Sale, sale["id"]).status)

        too_many = self.preview(sale, quantity=99)  # the counter hears the refusal while the customer is still there
        self.assertEqual(400, too_many.status_code, too_many.text)


if __name__ == "__main__":
    unittest.main()
