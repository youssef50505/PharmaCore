"""The Received card on a dated statement counts money banked outside those dates.

Probe (critic lane): statement() sums each in-range claim's lifetime settled_amount into totals.settled, while the
settlements list right below it is filtered by the statement's own dates. Print last month's statement after the
company paid this month and the Received card says the money came in last month, while the page lists no settlement.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_received_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'received.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, SaleClaim, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class InsuranceStatementReceivedPeriodTests(unittest.TestCase):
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

    def mk(self):
        type(self).n += 1
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": f"RecvCo{self.n}", "default_coverage_pct": 0})
        self.assertEqual(co.status_code, 200, co.text)
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"RecvCust{self.n}", "phone": f"0120002{self.n:04d}", "address": "12 Nile Street"})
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

    def test_a_dated_statement_counts_only_money_its_own_settlements_allocated(self):
        co, cu, pol = self.mk()
        sale = self.sell(cu, pol)
        share = Decimal(str(sale["insurance"]["company_share"]))
        self.assertGreater(share, Decimal("0"))

        # the invoice was booked a month ago; the company paid it today
        today = clock.today()
        booked = today - timedelta(days=30)
        db = SessionLocal()
        try:
            claim = db.query(SaleClaim).filter(SaleClaim.sale_id == sale["id"]).one()
            claim.created_at = datetime.combine(booked, time.min)
            db.commit()
        finally:
            db.close()
        paid = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                           json={"amount": float(share), "reference": "PAID-TODAY"})
        self.assertEqual(paid.status_code, 200, paid.text)

        def stmt(**params):
            r = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin, params=params)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()

        # 1. the window the invoice was booked in: no settlement of that window allocated any money
        booked_window = stmt(**{"from": (today - timedelta(days=45)).isoformat(),
                                "to": (today - timedelta(days=15)).isoformat()})
        self.assertEqual(len(booked_window["lines"]), 1, "the invoice belongs to that window")
        self.assertEqual(booked_window["settlements"], [], "the money was banked after this window")
        self.assertEqual(Decimal(str(booked_window["totals"]["settled"])), Decimal("0"),
                         "the Received card must count only what this window's settlements allocated")

        # 2. the window the money was banked in: its own settlement allocated the full share
        paid_window = stmt(**{"from": (today - timedelta(days=15)).isoformat(), "to": today.isoformat()})
        self.assertEqual([s["reference"] for s in paid_window["settlements"]], ["PAID-TODAY"])
        self.assertEqual(Decimal(str(paid_window["totals"]["settled"])), share,
                         "the Received card must count the money this window's settlements allocated")

        # 3. undated (what the screen opens with): lifetime figures, unchanged
        everything = stmt()
        self.assertEqual(Decimal(str(everything["totals"]["settled"])), share)

    def test_a_settlement_inside_the_window_counts_even_when_it_pays_an_older_invoice(self):
        co, cu, pol = self.mk()
        sale = self.sell(cu, pol)
        share = Decimal(str(sale["insurance"]["company_share"]))
        self.assertGreater(share, Decimal("0"))
        today = clock.today()
        db = SessionLocal()
        try:
            claim = db.query(SaleClaim).filter(SaleClaim.sale_id == sale["id"]).one()
            claim.created_at = datetime.combine(today - timedelta(days=90), time.min)  # booked long before this window
            db.commit()
        finally:
            db.close()
        paid = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                           json={"amount": float(share), "reference": "PAID-OLD"})
        self.assertEqual(paid.status_code, 200, paid.text)

        window = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin,
                            params={"from": (today - timedelta(days=15)).isoformat(), "to": today.isoformat()})
        self.assertEqual(window.status_code, 200, window.text)
        body = window.json()
        self.assertEqual(body["lines"], [], "the invoice was booked outside this window")
        self.assertEqual([s["reference"] for s in body["settlements"]], ["PAID-OLD"])
        self.assertEqual(Decimal(str(body["totals"]["settled"])), share,
                         "the card counts what this window's own settlement allocated, whichever invoice it paid")


if __name__ == "__main__":
    unittest.main()
