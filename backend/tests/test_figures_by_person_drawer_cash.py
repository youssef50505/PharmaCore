"""The owner's per-person drawer breakdown has to add up to the drawer itself. Cash a customer pays toward his debt,
and cash an insurance company pays into the drawer, both land in that drawer; if the per-person rows leave them out,
the persons' nets do not explain the drawer's expected cash and the owner cannot see who took that money."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_byperson_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'b.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class FiguresByPersonDrawerCashTests(unittest.TestCase):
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

    def setUp(self):
        r = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 200})
        self.assertEqual(r.status_code, 200, r.text)
        self.shift = r.json()

    def close_and_view(self):
        """Close the drawer at its expected cash and read back what the owner sees."""
        db = SessionLocal()
        try:
            expected = shift_figures(db, db.get(Shift, self.shift["id"]))["expected_cash"]
        finally:
            db.close()
        r = self.c.post(f"/api/shifts/{self.shift['id']}/close", headers=self.admin,
                        json={"counted_cash": expected, "close_reason": "the owner counted the till"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(Decimal(str(r.json().get("difference", 0))), Decimal("0"))
        return r.json()

    def cash_sale(self, tag="1"):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return Decimal(str(r.json()["total_amount"]))

    def test_a_cash_debt_collection_shows_against_the_person_who_took_it(self):
        sale = self.cash_sale()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "Debtor", "phone": "01200070001", "address": "12 Nile Street"}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "credit", "amount_paid": 0,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        debt = Decimal(str(r.json()["total_amount"]))
        pay = self.c.post(f"/api/customers/{cu['id']}/payments", headers=self.admin,
                          json={"branch_id": 1, "amount": float(debt), "method": "cash"})
        self.assertEqual(pay.status_code, 200, pay.text)

        view = self.close_and_view()
        people = view["by_person"]
        net_sum = sum((Decimal(str(p["net"])) for p in people), Decimal("0"))
        drawer = Decimal(str(view["figures"]["expected_cash"])) - Decimal(str(view["opening_cash"]))
        self.assertEqual(net_sum, drawer, "the persons' nets do not add up to the drawer")
        collected = sum((Decimal(str(p.get("cash_debt_collections", 0))) for p in people), Decimal("0"))
        self.assertEqual(collected, debt, "the cash a customer paid toward his debt is not against the person who took it")
        self.assertGreaterEqual(sale, 0)

    def test_company_cash_paid_into_the_drawer_shows_against_the_person_who_took_it(self):
        self.cash_sale("2")
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "CoP", "default_coverage_pct": 0}).json()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "CustP", "phone": "01200070002", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": "MP", "coverage_pct": 100}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "cash", "amount_paid": 0,
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        share = Decimal(str(r.json()["insurance"]["company_share"]))
        self.assertGreater(share, 0)
        st = self.c.post(f"/api/insurance/companies/{co['id']}/settlements", headers=self.admin,
                         json={"amount": float(share), "method": "cash", "branch_id": 1, "shift_id": self.shift["id"]})
        self.assertEqual(st.status_code, 200, st.text)

        view = self.close_and_view()
        people = view["by_person"]
        net_sum = sum((Decimal(str(p["net"])) for p in people), Decimal("0"))
        drawer = Decimal(str(view["figures"]["expected_cash"])) - Decimal(str(view["opening_cash"]))
        self.assertEqual(net_sum, drawer, "the persons' nets do not add up to the drawer")
        took = sum((Decimal(str(p.get("cash_claim_settlements", 0))) for p in people), Decimal("0"))
        self.assertEqual(took, share, "the company cash that went into the drawer is not against the person who took it")
