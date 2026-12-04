"""The person counting the drawer must not see any part of what the drawer should hold.

A company paying cash for its claims is cash in, and the drawer's expected cash counts it; the staff view hides
expected cash and every other cash-in component, but `cash_claim_settlements` stayed in the payload, so the cashier
about to count blind could narrow the expected figure by that amount."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_blindclaim_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'b.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class BlindCloseClaimSettlementTests(unittest.TestCase):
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
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharmacist", "pharma123")
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        r = cls.c.post("/api/shifts/open", headers=cls.pharm,
                       json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 100})
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def figures(self, headers):
        body = self.c.get("/api/shifts/current", headers=headers).json()
        shift = body.get("shift") if isinstance(body, dict) else None
        return (shift or {}).get("figures") or {}

    def test_the_company_cash_in_the_drawer_is_not_shown_to_the_person_counting(self):
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "BlindCo", "default_coverage_pct": 50}).json()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "Blind Cust", "phone": "01100008888", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"]}).json()
        sale = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "insurance_policy_id": pol["id"], "payment_method": "cash",
            "amount_paid": float(self.price), "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        share = Decimal(str(sale.json()["insurance"]["company_share"]))
        st = self.c.post(f"/api/insurance/companies/{co['id']}/settlements", headers=self.admin,
                         json={"amount": float(share), "method": "cash", "shift_id": self.shift_id})
        self.assertEqual(st.status_code, 200, st.text)
        owner = self.figures(self.admin)
        self.assertEqual(Decimal(str(owner.get("cash_claim_settlements", 0))), share, owner)
        staff = self.figures(self.pharm)
        self.assertNotIn("cash_claim_settlements", staff,
                         f"the person counting the drawer sees part of the expected cash: {staff}")
        for hidden in ("expected_cash", "cash_sales", "cash_refunds", "cash_expenses", "cash_supplier_payments",
                       "cash_debt_collections", "cash_delivery_remittances"):
            self.assertNotIn(hidden, staff, staff)
