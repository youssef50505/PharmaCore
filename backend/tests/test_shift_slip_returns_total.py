"""The shift closing slip's returns line is the shift's returns, not its cash refunds. Issue #1483.

`returns_total` on the closing summary was set to the shift's cash refunds, so a shift that took back 200.00 (an insured
return and a credit return, 100.00 each) printed 50.00 and disagreed with the shift's own figures and the day sheet; a
shift whose returns were all on credit printed no returns line at all."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_slip_returns_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ShiftSlipReturnsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            med.selling_price = 100.0
            cls.med_id = med.id
            db.commit()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        r = cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 500})
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]
        cust = cls.c.post("/api/customers", headers=cls.admin, json={"name_en": "Slip", "phone": "01200001483", "address": "12 Nile Street"}).json()["id"]
        co = cls.c.post("/api/insurance/companies", headers=cls.admin, json={"name_en": "SlipCo", "default_coverage_pct": 0}).json()["id"]
        pol = cls.c.post(f"/api/customers/{cust}/policies", headers=cls.admin, json={"company_id": co, "member_no": "S1", "coverage_pct": 50}).json()["id"]
        cls.cust, cls.pol = cust, pol

    def sell(self, method, paid, **extra):
        r = self.c.post("/api/sales", headers=self.pharm, json={
            "branch_id": 1, "payment_method": method, "amount_paid": paid, "customer_id": self.cust,
            "items": [{"medicine_id": self.med_id, "quantity": 2}], **extra})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def one_box_back(self, sale):
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.pharm,
                        json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "qc"})
        self.assertEqual(r.status_code, 200, r.text)

    def close_and_summary(self):
        # the cashier's own view is blind to the expected cash; the owner reads it to count the drawer right
        fig = self.c.get("/api/shifts/current", headers=self.admin, params={"branch_id": 1}).json()["shift"]["figures"]
        done = self.c.post(f"/api/shifts/{self.shift_id}/close", headers=self.pharm,
                           json={"counted_cash": fig["expected_cash"], "notes": ""})
        self.assertEqual(done.status_code, 200, done.text)
        r = self.c.get(f"/api/shifts/{self.shift_id}/summary", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return fig, r.json()

    def test_the_slip_reads_the_returns_the_shift_took_back(self):
        self.one_box_back(self.sell("cash", 1000, insurance_policy_id=self.pol))  # 100.00 back, 50.00 of it the insurer's
        self.one_box_back(self.sell("credit", 0))  # 100.00 back, all of it debt cancelled
        fig, summary = self.close_and_summary()
        self.assertEqual(fig["returns_total"], 200.0)
        self.assertEqual(summary["returns_total"], 200.0)  # the slip says what the shift screen says
        self.assertEqual(summary["cash_refunds"], 50.0)  # the drawer line stays its own figure


if __name__ == "__main__":
    unittest.main()
