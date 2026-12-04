"""The owner's daily closing has to know about cash a company paid into a drawer: the shift's expected cash counts it,
so the day's recorded drawer cash must count it too, or the closing's own two numbers disagree by that amount."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closing_settle_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'c.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DailyClosingSettlementCashTests(unittest.TestCase):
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
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def insured_sale(self, tag="1"):
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": f"Co{tag}", "default_coverage_pct": 0}).json()
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"Cust{tag}", "phone": f"0120005{str(tag).zfill(4)}", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": f"M{tag}", "coverage_pct": 100}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "cash", "amount_paid": 0,
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return co["id"], Decimal(str(r.json()["insurance"]["company_share"]))

    def closing(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_company_cash_paid_into_a_drawer_is_in_the_day_s_recorded_cash(self):
        before = self.closing()["reconciliation"]
        shift = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 100}).json()
        co, share = self.insured_sale("1")
        self.assertGreater(share, 0)
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash", "branch_id": 1, "shift_id": shift["id"]})
        self.assertEqual(r.status_code, 200, r.text)

        db = SessionLocal()
        try:
            expected = shift_figures(db, db.get(Shift, shift["id"]))["expected_cash"]
        finally:
            db.close()
        closed = self.c.post(f"/api/shifts/{shift['id']}/close", headers=self.admin, json={"counted_cash": expected})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertAlmostEqual(float(closed.json()["difference"]), 0, places=2)

        after = self.closing()
        rec = after["reconciliation"]
        self.assertAlmostEqual(rec.get("claim_settlements_cash", 0) - before.get("claim_settlements_cash", 0), float(share), places=2)
        self.assertAlmostEqual(rec["net_cash_recorded"] - before["net_cash_recorded"], float(share), places=2)
        self.assertAlmostEqual(after["claim_settlements"]["cash_into_drawer"], float(share), places=2)
        ex = self.c.get("/api/finance/daily-closing/export", headers=self.admin,
                        params={"day": clock.today().isoformat(), "fmt": "xlsx"})
        self.assertEqual(ex.status_code, 200, ex.text[:200])

    def test_company_cash_sent_to_the_safe_is_not_drawer_cash(self):
        before = self.closing()["reconciliation"]
        shift = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 40}).json()
        co, share = self.insured_sale("2")
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash"})  # no drawer: the safe
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.post(f"/api/shifts/{shift['id']}/close", headers=self.admin, json={"counted_cash": 40}).status_code, 200)
        after = self.closing()["reconciliation"]
        self.assertAlmostEqual(after.get("claim_settlements_cash", 0) - before.get("claim_settlements_cash", 0), 0, places=2)
        self.assertAlmostEqual(after["net_cash_recorded"] - before["net_cash_recorded"], 0, places=2)
