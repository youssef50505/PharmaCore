"""A settlement the company never actually paid (a bounced cheque, a transfer booked twice, a cash hand-over that
went back) has to be undoable. The void keeps the row and its month untouched - a closed month is never edited - and
books the reversal in the open month with a line that names the month it came from. The claim owes the money again,
and every surface that reads settlements stops counting the voided one."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_settle_void_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ClaimSettlement, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.finance.period_close import close_month, reopen_month  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ClaimSettlementVoidTests(unittest.TestCase):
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
            cls.admin_user_id = db.query(User).filter(User.username == "admin").first().id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def tearDown(self):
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
        cu = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"Cust{tag}", "phone": f"0120008{str(tag).zfill(4)}", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"], "member_no": f"M{tag}", "coverage_pct": pct}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "cash", "amount_paid": 0,
            "insurance_policy_id": pol["id"], "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return co["id"], Decimal(str(r.json()["insurance"]["company_share"]))

    def settle(self, co, amount, **extra):
        body = {"amount": float(amount), "method": "bank"}
        body.update(extra)
        r = self.c.post(f"/api/insurance/companies/{co}/settlements", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def void(self, co, sid, reason="the cheque bounced"):
        return self.c.post(f"/api/insurance/companies/{co}/settlements/{sid}/void", headers=self.admin,
                           json={"reason": reason})

    def statement(self, co):
        r = self.c.get(f"/api/insurance/companies/{co}/statement", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_void_puts_the_amount_back_on_the_claim(self):
        self.open_shift(50.0)
        co, share = self.insured_sale(tag="1")
        sid = self.settle(co, share)
        after_settle = self.statement(co)
        self.assertAlmostEqual(float(after_settle["totals"]["outstanding"]), 0.0, places=2)
        self.assertAlmostEqual(float(after_settle["totals"]["settled"]), float(share), places=2)

        r = self.void(co, sid)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNotNone(r.json().get("voided_at"))

        after_void = self.statement(co)
        self.assertAlmostEqual(float(after_void["totals"]["outstanding"]), float(share), places=2)  # owes it again
        self.assertAlmostEqual(float(after_void["totals"]["settled"]), 0.0, places=2)
        self.assertIsNotNone(after_void["settlements"][0]["voided_at"])  # still on the statement, marked
        self.assertEqual(after_void["settlements"][0]["void_reason"], "the cheque bounced")

    def test_void_needs_a_reason_and_refuses_a_second_void(self):
        self.open_shift(50.0)
        co, share = self.insured_sale(tag="2")
        sid = self.settle(co, share)
        empty = self.void(co, sid, reason="   ")
        self.assertEqual(empty.status_code, 400, empty.text)
        self.assertEqual(empty.json().get("code"), "void_reason_required")
        self.assertEqual(self.void(co, sid).status_code, 200)
        again = self.void(co, sid)
        self.assertEqual(again.status_code, 409, again.text)
        self.assertEqual(again.json().get("code"), "claim_settlement_already_voided")

    def test_a_voided_cash_settlement_leaves_the_drawer(self):
        shift_id = self.open_shift(50.0)
        co, share = self.insured_sale(tag="3")
        sid = self.settle(co, share, method="cash", branch_id=1, shift_id=shift_id)
        db = SessionLocal()
        try:
            self.assertAlmostEqual(float(shift_figures(db, db.get(Shift, shift_id))["expected_cash"]), 50.0 + float(share), places=2)
        finally:
            db.close()
        self.assertEqual(self.void(co, sid).status_code, 200)
        db = SessionLocal()
        try:
            self.assertAlmostEqual(float(shift_figures(db, db.get(Shift, shift_id))["expected_cash"]), 50.0, places=2)
        finally:
            db.close()
        closing = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"branch_id": 1}).json()
        self.assertAlmostEqual(float(closing["claim_settlements"]["cash_into_drawer"]), 0.0, places=2)

    def test_a_void_in_a_closed_month_lands_in_the_open_month(self):
        self.open_shift(50.0)
        co, share = self.insured_sale(tag="4")
        sid = self.settle(co, share)
        today = clock.today()
        last_month_day = today.replace(day=1) - timedelta(days=1)
        month = last_month_day.strftime("%Y-%m")
        db = SessionLocal()
        try:
            # the settlement was booked last month, and last month is closed
            st = db.get(ClaimSettlement, sid)
            st.created_at = datetime(last_month_day.year, last_month_day.month, 5, 10, 0, 0)
            db.commit()
            close_month(db, db.get(User, self.admin_user_id), month, "counted")
            before = [e for e in journal(db, last_month_day.replace(day=1), last_month_day) if e["source"] == "claim_settlements"]
            self.assertEqual(len(before), 1)  # booked in the month it happened in, and it stays there
        finally:
            db.close()
        try:
            r = self.void(co, sid)
            self.assertEqual(r.status_code, 200, r.text)  # the owner's void is the approval; no reopen
            db = SessionLocal()
            try:
                still = [e for e in journal(db, last_month_day.replace(day=1), last_month_day) if e["source"] == "claim_settlements"]
                self.assertEqual(len(still), 1, still)  # the closed month did not change
                entries = [e for e in journal(db, today.replace(day=1), today) if e["source"] == "claim_settlements"]
                self.assertEqual(len(entries), 1, entries)  # the reversal lands in the open month
                reversal = entries[0]
                self.assertEqual(reversal["date"], today)
                self.assertIn(month, reversal["memo"])  # names the month it came from
                self.assertEqual(sum(d for _, d, _ in reversal["lines"]), sum(c for _, _, c in still[0]["lines"]))
                self.assertEqual(sum(c for _, _, c in reversal["lines"]), sum(d for _, d, _ in still[0]["lines"]))
            finally:
                db.close()
        finally:
            db = SessionLocal()
            try:
                reopen_month(db, db.get(User, self.admin_user_id), month, "test cleanup")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
