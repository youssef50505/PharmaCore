"""A claim the company has already paid for, then reversed by a return, is a credit on the statement: the line says
so in its own field instead of showing a minus figure under Owed. Totals and the ledger keep the same numbers."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inscredit_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ic.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class InsuranceStatementCreditLineTests(unittest.TestCase):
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
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        cls.c.post("/api/shifts/open", headers=cls.pharm,
                   json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 500})

    def test_a_claim_paid_then_reversed_reads_as_a_credit_and_the_totals_do_not_move(self):
        cust = self.c.post("/api/customers", headers=self.admin,
                           json={"name_en": "Credit Cust", "phone": "01200099777", "address": "7 Nile"}).json()
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "Credit Co", "default_coverage_pct": 50}).json()
        pol = self.c.post(f"/api/customers/{cust['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": "C1", "coverage_pct": 50}).json()
        total = self.price * 2
        sale = self.c.post("/api/sales", headers=self.pharm, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": float(total / 2), "customer_id": cust["id"],
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        pay = self.c.post(f"/api/insurance/companies/{co['id']}/settlements", headers=self.admin,
                          json={"amount": float(total / 2), "method": "bank", "reference_no": "S1"})
        self.assertEqual(pay.status_code, 200, pay.text)
        ret = self.c.post(f"/api/sales/{sale.json()['id']}/returns", headers=self.pharm, json={
            "items": [{"sale_item_id": sale.json()["items"][0]["id"], "quantity": 1}], "reason": "one box back"})
        self.assertEqual(ret.status_code, 200, ret.text)

        stmt = self.c.get(f"/api/insurance/companies/{co['id']}/statement", headers=self.admin).json()
        line = stmt["lines"][0]
        company = Decimal(str(line["company_share"]))
        reversed_part = Decimal(str(line["reversed"]))
        # the signed figure stays: every consumer that nets the line keeps working
        self.assertEqual(Decimal(str(line["outstanding"])), company - reversed_part - Decimal(str(line["settled"])))
        self.assertLess(Decimal(str(line["outstanding"])), 0)
        # and the line carries the credit it represents, so a statement can print it as money owed back
        self.assertEqual(Decimal(str(line["credit"])), -(company - reversed_part - Decimal(str(line["settled"]))))

        # the totals are the same numbers as before plus the running balance they now carry (#1847), and the ledger
        # still ties to them
        signed = company - reversed_part - Decimal(str(line["settled"]))
        self.assertEqual(stmt["totals"], {"opening": 0.0, "claimed": float(company), "reversed": float(reversed_part),
                                          "settled": float(company), "closing": float(signed),
                                          "outstanding": float(signed)})
        led = self.c.get("/api/ledger/reconciliation", headers=self.admin,
                         params={"as_of": clock.today().isoformat()}).json()
        self.assertEqual(led["insurance"]["difference"], 0.0)
        self.assertTrue(led["insurance"]["matches"])

    def test_an_open_claim_carries_no_credit(self):
        cust = self.c.post("/api/customers", headers=self.admin,
                           json={"name_en": "Open Cust", "phone": "01200099888", "address": "8 Nile"}).json()
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "Open Co", "default_coverage_pct": 50}).json()
        pol = self.c.post(f"/api/customers/{cust['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": "O1", "coverage_pct": 50}).json()
        total = self.price * 2
        sale = self.c.post("/api/sales", headers=self.pharm, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": float(total / 2), "customer_id": cust["id"],
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        line = self.c.get(f"/api/insurance/companies/{co['id']}/statement", headers=self.admin).json()["lines"][0]
        self.assertGreater(Decimal(str(line["outstanding"])), 0)
        self.assertEqual(Decimal(str(line["credit"])), Decimal("0"))


if __name__ == "__main__":
    unittest.main()
