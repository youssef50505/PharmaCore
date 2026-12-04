"""A company statement covers the dates it was asked for: the settlement list must not show money received outside it."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_range_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'range.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ClaimSettlement, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class InsuranceStatementRangeTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self):
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": "RangeCo", "default_coverage_pct": 0})
        self.assertEqual(co.status_code, 200, co.text)
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": "RangeCust", "phone": "01200099999", "address": "12 Nile Street"})
        self.assertEqual(cu.status_code, 200, cu.text)
        pol = self.c.post(f"/api/customers/{cu.json()['id']}/policies", headers=self.admin,
                          json={"company_id": co.json()["id"], "member_no": "M1", "coverage_pct": 100})
        self.assertEqual(pol.status_code, 200, pol.text)
        return co.json()["id"], cu.json()["id"], pol.json()["id"]

    def sell(self, cust, pol):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cust, "payment_method": "cash", "amount_paid": 0, "insurance_policy_id": pol,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_the_statement_lists_only_settlements_inside_its_dates(self):
        co, cu, pol = self.mk()
        a, b = self.sell(cu, pol), self.sell(cu, pol)
        share = a["insurance"]["company_share"]
        self.assertGreater(share, 0)
        first = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin, json={"amount": share, "reference": "OLD"})
        self.assertEqual(first.status_code, 200, first.text)
        second = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin, json={"amount": share, "reference": "NEW"})
        self.assertEqual(second.status_code, 200, second.text)

        # the first settlement was banked two months ago: it belongs to an older statement, not this one
        today = clock.today()
        old_day = today - timedelta(days=60)
        db = SessionLocal()
        try:
            row = db.get(ClaimSettlement, first.json()["id"])
            row.created_at = datetime.combine(old_day, time.min)
            db.commit()
        finally:
            db.close()

        st = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin,
                        params={"from": (today - timedelta(days=30)).isoformat()}).json()
        self.assertEqual([s["id"] for s in st["settlements"]], [second.json()["id"]])

        both = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin,
                          params={"from": old_day.isoformat()}).json()
        self.assertEqual([s["id"] for s in both["settlements"]], [first.json()["id"], second.json()["id"]])

        none = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin,
                          params={"to": (old_day + timedelta(days=1)).isoformat()}).json()
        self.assertEqual([s["id"] for s in none["settlements"]], [first.json()["id"]])
