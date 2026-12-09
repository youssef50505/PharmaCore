"""A company that pays its claim in cash hands it to a person at a counter. When the settlement names the drawer it
was paid into, that drawer's expected cash must include it, so the close matches and the books count the money once.
A settlement with no drawer (every settlement recorded before this, and cash that goes to the safe) must stay out of
every drawer."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_settle_drawer_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ClaimSettlement, Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.finance.ledger import balance_sheet  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ClaimSettlementDrawerTests(unittest.TestCase):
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

    def tearDown(self):
        # every test leaves the branch with no open drawer, so the next one can open its own
        while True:
            db = SessionLocal()
            try:
                sh = db.query(Shift).filter(Shift.status == "open").first()
                if sh is None:
                    break
                expected = shift_figures(db, sh)["expected_cash"]
                sid = sh.id
            finally:
                db.close()
            self.close_shift(sid, expected)

    def open_shift(self, opening=100.0):
        r = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": opening})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def close_shift(self, shift_id, counted):
        return self.c.post(f"/api/shifts/{shift_id}/close", headers=self.admin,
                           json={"counted_cash": counted, "difference_reason": "probe",
                                 "close_reason": "the owner counted the till"})

    def insured_sale(self, pct=100, tag="1"):
        co = self.c.post("/api/insurance/companies", headers=self.admin, json={"name_en": f"Co{tag}", "default_coverage_pct": 0}).json()
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"Cust{tag}", "phone": f"0120009{str(tag).zfill(4)}", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": f"M{tag}", "coverage_pct": pct}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "cash", "amount_paid": 0,
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return co["id"], Decimal(str(r.json()["insurance"]["company_share"]))

    def figures(self, shift_id):
        db = SessionLocal()
        try:
            return shift_figures(db, db.get(Shift, shift_id))
        finally:
            db.close()

    def cash_and_overage(self):
        db = SessionLocal()
        try:
            bs = balance_sheet(db, clock.today())
            cash = next((Decimal(str(a["amount"])) for a in bs["assets"] if a["code"] == "1000"), Decimal("0"))
            over = next((Decimal(str(a["amount"])) for a in bs.get("income", []) if a["code"] == "4700"), Decimal("0")) if isinstance(bs.get("income"), list) else Decimal("0")
            return cash, over
        finally:
            db.close()

    def test_cash_paid_into_a_named_drawer_reaches_it_and_the_books_count_it_once(self):
        shift_id = self.open_shift(100.0)
        co, share = self.insured_sale(tag="1")
        self.assertGreater(share, 0)
        cash_before, _ = self.cash_and_overage()
        before = self.figures(shift_id)
        self.assertAlmostEqual(before["expected_cash"], 100.0, places=2)

        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash", "branch_id": 1, "shift_id": shift_id})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("shift_id"), shift_id)

        after = self.figures(shift_id)
        self.assertAlmostEqual(after["expected_cash"], 100.0 + float(share), places=2)
        self.assertAlmostEqual(after.get("cash_claim_settlements", 0), float(share), places=2)
        cash_after, _ = self.cash_and_overage()
        self.assertAlmostEqual(float(cash_after - cash_before), float(share), places=2)

        closed = self.close_shift(shift_id, after["expected_cash"])
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertAlmostEqual(float(closed.json()["difference"]), 0, places=2)
        _, overage = self.cash_and_overage()
        self.assertAlmostEqual(float(overage), 0, places=2)  # no phantom income: the cash was already booked
        cash_closed, _ = self.cash_and_overage()
        # closing the shift hands the 100 change float back to the safe (#1882), so the drawer drops by exactly the
        # float and the pharmacy's cash is unchanged: the day's settlement share is still what it gained
        self.assertAlmostEqual(float(cash_closed - cash_before), float(share) - 100.0, places=2)

    def test_a_settlement_with_no_drawer_stays_out_of_every_drawer(self):
        shift_id = self.open_shift(50.0)
        co, share = self.insured_sale(tag="2")
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json().get("shift_id"))
        after = self.figures(shift_id)
        self.assertAlmostEqual(after["expected_cash"], 50.0, places=2)  # the safe, not the till
        self.assertAlmostEqual(after.get("cash_claim_settlements", 0), 0, places=2)
        # a row written before this feature (no drawer at all) never appears in a later drawer either
        db = SessionLocal()
        try:
            row = db.get(ClaimSettlement, r.json()["id"])
            row.branch_id, row.shift_id = None, None
            db.commit()
        finally:
            db.close()
        closed = self.close_shift(shift_id, 50.0)
        self.assertEqual(closed.status_code, 200, closed.text)
        later = self.open_shift(10.0)
        self.assertAlmostEqual(self.figures(later)["expected_cash"], 10.0, places=2)

    def test_an_untagged_settlement_with_a_branch_never_charges_the_open_drawer(self):
        """A settlement written before drawers were recorded carries the branch but no shift (the model says such a row
        "stays out of every drawer's expected cash", and the daily closing counts it outside the drawers). The shift
        reader must agree, or the till asks the cashier for money that went to the safe."""
        shift_id = self.open_shift(50.0)
        co, share = self.insured_sale(tag="5")
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = db.get(ClaimSettlement, r.json()["id"])
            row.branch_id, row.shift_id = 1, None  # the shape a row written before drawers has
            db.commit()
        finally:
            db.close()
        closing = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"branch_id": 1}).json()
        self.assertAlmostEqual(float(closing["claim_settlements"]["cash_into_drawer"]), 0.0, places=2)
        after = self.figures(shift_id)
        self.assertAlmostEqual(after["expected_cash"], 50.0, places=2)  # the safe, not the till

    def test_a_closed_shift_keeps_counting_an_untagged_settlement_in_its_window(self):
        """A closed shift reports the figures it was closed on, so an untagged settlement inside its window still counts
        there, even though an open drawer leaves it out. This is the rule `drawer_condition` documents, and the reason
        the untagged row is excluded from the open drawer only."""
        shift_id = self.open_shift(50.0)
        co, share = self.insured_sale(tag="6")
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            row = db.get(ClaimSettlement, r.json()["id"])
            row.branch_id, row.shift_id = 1, None  # the shape a row written before drawers has
            db.commit()
        finally:
            db.close()
        self.assertAlmostEqual(self.figures(shift_id)["expected_cash"], 50.0, places=2)  # the open till leaves it out
        closed = self.close_shift(shift_id, 50.0)
        self.assertEqual(closed.status_code, 200, closed.text)
        after = self.figures(shift_id)
        self.assertAlmostEqual(after.get("cash_claim_settlements", 0), float(share), places=2)
        self.assertAlmostEqual(after["expected_cash"], 50.0 + float(share), places=2)

    def test_a_drawer_cannot_be_named_for_a_transfer(self):
        shift_id = self.open_shift(20.0)
        co, share = self.insured_sale(tag="3")
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "bank", "branch_id": 1, "shift_id": shift_id})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "settlement_drawer_not_cash")
        self.assertAlmostEqual(self.figures(shift_id)["expected_cash"], 20.0, places=2)

    def test_a_drawer_that_is_not_open_is_refused(self):
        shift_id = self.open_shift(30.0)
        co, share = self.insured_sale(tag="4")
        self.assertEqual(self.close_shift(shift_id, 30.0).status_code, 200)
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin,
                        json={"amount": float(share), "method": "cash", "branch_id": 1, "shift_id": shift_id})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "settlement_shift_not_open")
