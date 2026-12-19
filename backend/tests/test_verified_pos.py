"""Rules proved by hand at the counter, kept as executable checks (POS / cashier lane).

Every test here measures a number and states what it expected against what it got. No mocks, no
fixtures of the answer: the app, a real SQLite database and the same HTTP routes the till calls.

Green = the rule holds on main today. A method marked `expectedFailure` is a rule that is written
down and still broken: it names the issue, and the day the fix lands the test turns into an
"unexpected success" so the marker gets removed with the fix.

Run: python -m pytest backend/tests/test_verified_pos.py -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verifiedpos_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'verifiedpos.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from sqlalchemy import or_  # noqa: E402

from app.models import Customer, Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BRANCH = 1
OPENING = 100.0


def money(value):
    return round(float(value or 0), 2)


class VerifiedPosRules(unittest.TestCase):
    """One rule per test. Each test owns its drawer and closes it again."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
            cls.pharmacist_id = db.query(User).filter(User.username == "pharmacist").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = cls._login("admin", "admin123")
        cls.pharmacist = cls._login("pharmacist", "pharma123")
        listed = cls.c.get("/api/medicines?limit=200", headers=cls.admin).json()
        on_shelf = [m for m in listed
                    if (m.get("available_quantity") or 0) >= 6 and not m.get("controlled_class")]
        assert on_shelf, "the seeded catalogue has no plain medicine with 6+ in stock"
        cls.cheap = min(on_shelf, key=lambda m: m["selling_price"])
        cls.dear = max((m for m in on_shelf if money(m["selling_price"]) > 200),
                       key=lambda m: m["selling_price"])

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def _login(cls, username, password):
        r = cls.c.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, f"login of {username} failed: {r.status_code} {r.text}"
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    # ---------- plumbing ----------
    def setUp(self):
        self.shift_id = None
        self.customer_id = None
        self._restock()
        self._open_shift()

    def _restock(self):
        """Each test starts with shelf stock, so one test never runs the next one dry."""
        for med in (self.cheap, self.dear):
            r = self.c.post("/api/medicines/batches", headers=self.admin,
                            json={"medicine_id": med["id"], "branch_id": 1, "batch_number": f"QC-{med['id']}-{self._testMethodName}"[:80],
                                  "quantity": 200, "purchase_price": money(med["selling_price"] * 0.6),
                                  "selling_price": med["selling_price"], "expiry_date": "2030-12-31"})
            self.assertEqual(r.status_code, 200, f"restocking {med['name_en']} failed: {r.status_code} {r.text}")

    def tearDown(self):
        if self.shift_id:
            try:
                expected = self.expected_cash()
                self.c.post(f"/api/shifts/{self.shift_id}/close", headers=self.admin,
                            json={"counted_cash": expected, "notes": "teardown",
                                  "difference_reason": "test teardown", "close_reason": "test teardown"})
            except Exception:  # a test that already closed its drawer, or left it unusable
                pass

    def _open_shift(self, opening=OPENING, as_pharmacist=False):
        if self.shift_id:  # a test that wants its own opener starts from an empty drawer
            self.close_shift()
            self.shift_id = None
        opener = self.pharmacist if as_pharmacist else self.admin
        r = self.c.post("/api/shifts/open", headers=opener, json={"branch_id": BRANCH, "opening_cash": opening})
        self.assertEqual(r.status_code, 200, f"opening a shift failed: {r.status_code} {r.text}")
        self.shift_id = r.json()["id"]
        return self.shift_id

    def figures(self):
        r = self.c.get(f"/api/shifts/current?branch_id={BRANCH}", headers=self.admin)
        self.assertEqual(r.status_code, 200, f"reading the open shift failed: {r.status_code} {r.text}")
        return r.json()["shift"]["figures"]

    def expected_cash(self):
        return money(self.figures()["expected_cash"])

    def sheet(self, shift_id):
        r = self.c.get(f"/api/shifts/{shift_id}/summary", headers=self.admin)
        self.assertEqual(r.status_code, 200, f"reading the close sheet failed: {r.status_code} {r.text}")
        return r.json()

    def new_customer(self, name="QC Verified", phone="01000000555", limit=None):
        db = SessionLocal()
        try:
            cust = Customer(name_en=name, name_ar=name, phone=phone, address="Ismailia, Egypt")
            db.add(cust)
            db.commit()
            self.customer_id = cust.id
        finally:
            db.close()
        if limit is not None:
            r = self.c.put(f"/api/customers/{self.customer_id}", headers=self.admin, json={"credit_limit": limit})
            self.assertEqual(r.status_code, 200, f"setting the credit limit failed: {r.status_code} {r.text}")
        return self.customer_id

    def sell(self, medicine, quantity=1, method="cash", paid=None, insurance_policy_id=None, customer_id=None):
        body = {"branch_id": BRANCH, "items": [{"medicine_id": medicine["id"], "quantity": quantity}],
                "payment_method": method, "amount_paid": money(medicine["selling_price"] * quantity) if paid is None else paid}
        if customer_id:
            body["customer_id"] = customer_id
        if insurance_policy_id:
            body["insurance_policy_id"] = insurance_policy_id
        r = self.c.post("/api/sales", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, f"selling {medicine['name_en']} failed: {r.status_code} {r.text}")
        return r.json()

    def give_back(self, sale, quantity=1, reason="verified rule", method=None, headers=None):
        line = sale["items"][0]
        body = {"items": [{"sale_item_id": line["id"], "quantity": quantity, "unit": line.get("unit") or "box"}],
                "reason": reason}
        if method is not None:
            body["refund_method"] = method
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=headers or self.admin, json=body)

    def debt_of(self, customer_id):
        db = SessionLocal()
        try:
            return money(db.query(Customer).filter(Customer.id == customer_id).first().debt_balance)
        finally:
            db.close()

    def current_shift(self):
        r = self.c.get(f"/api/shifts/current?branch_id={BRANCH}", headers=self.admin)
        self.assertEqual(r.status_code, 200, f"reading the open shift failed: {r.status_code} {r.text}")
        return r.json()["shift"]

    def day_returns_by_method(self):
        """What the day's books say came back, per rail."""
        day = self.current_shift()["opened_at"][:10]
        r = self.c.get("/api/finance/daily-closing", params={"day": day}, headers=self.admin)
        self.assertEqual(r.status_code, 200, f"reading the day report failed: {r.status_code} {r.text}")
        # the response must be for the day that was asked for: an unknown query name is dropped silently, so a
        # 200 alone does not prove the endpoint answered this question (#2061)
        self.assertEqual(r.json().get("day"), day,
                         f"the day report answered for {r.json().get('day')}, not the {day} asked for")
        rows = (r.json().get("returns") or {}).get("by_method") or []
        return {row["method"]: money(row["amount"]) for row in rows}

    def close_shift(self, counted=None, shift_id=None):
        sid = shift_id or self.shift_id
        if counted is None:
            counted = self.expected_cash()
        r = self.c.post(f"/api/shifts/{sid}/close", headers=self.admin,
                        json={"counted_cash": counted, "notes": "close",
                              "difference_reason": "verified rule", "close_reason": "verified rule"})
        return r

    # ================= green: rules that hold today =================
    def test_dearer_exchange_leaves_the_drawer_at_opening_plus_the_new_sale(self):
        """Returning a cheap item and selling a dearer one moves the drawer by the dearer price only."""
        before = self.expected_cash()
        first = self.sell(self.cheap)
        cheap_total = money(first["total_amount"])
        r = self.give_back(first)
        self.assertEqual(r.status_code, 200, f"return refused: {r.status_code} {r.text}")
        self.assertEqual(money(r.json()["refund_amount"]), cheap_total,
                         f"refund: expected {cheap_total:.2f}, got {money(r.json()['refund_amount']):.2f}")
        second = self.sell(self.dear)
        dear_total = money(second["total_amount"])
        got = self.expected_cash()
        self.assertEqual(got, money(before + dear_total),
                         f"expected cash: expected {money(before + dear_total):.2f} "
                         f"(opening {before:.2f} + dearer sale {dear_total:.2f}), got {got:.2f}")

    def test_cheaper_exchange_hands_back_only_the_difference(self):
        """Returning a dearer item and selling a cheaper one leaves opening + the cheaper price in the drawer."""
        before = self.expected_cash()
        first = self.sell(self.dear)
        dear_total = money(first["total_amount"])
        r = self.give_back(first)
        self.assertEqual(r.status_code, 200, f"return refused: {r.status_code} {r.text}")
        self.assertEqual(money(r.json()["refund_amount"]), dear_total,
                         f"refund: expected {dear_total:.2f}, got {money(r.json()['refund_amount']):.2f}")
        second = self.sell(self.cheap)
        cheap_total = money(second["total_amount"])
        got = self.expected_cash()
        self.assertEqual(got, money(before + cheap_total),
                         f"expected cash: expected {money(before + cheap_total):.2f} "
                         f"(opening {before:.2f} + cheaper sale {cheap_total:.2f}), got {got:.2f}")

    def test_insurance_return_reverses_the_claim_and_pays_the_customer_share_in_cash(self):
        """The insurer's share never leaves the drawer: a full return reverses the claim and pays back only the cash."""
        r = self.c.post("/api/insurance/companies", headers=self.admin,
                        json={"name_en": "Verified Insurer", "default_coverage_pct": 80})
        self.assertEqual(r.status_code, 200, f"creating the insurer failed: {r.status_code} {r.text}")
        company_id = r.json()["id"]
        customer_id = self.new_customer(name="Insured", phone="01000000666")
        r = self.c.post(f"/api/customers/{customer_id}/policies", headers=self.admin,
                        json={"company_id": company_id, "coverage_pct": 80})
        self.assertEqual(r.status_code, 200, f"adding the policy failed: {r.status_code} {r.text}")
        policy_id = r.json()["id"]

        before = self.expected_cash()
        expected_total = money(self.dear["selling_price"] * 2)
        company_part = money(expected_total * 0.8)
        cash_part = money(expected_total - company_part)
        sale = self.sell(self.dear, quantity=2, paid=cash_part,
                         insurance_policy_id=policy_id, customer_id=customer_id)
        total = money(sale["total_amount"])
        self.assertEqual(total, expected_total,
                         f"insured bill total: expected {expected_total:.2f}, got {total:.2f}")
        after_sale = self.expected_cash()
        self.assertEqual(after_sale, money(before + cash_part),
                         f"expected cash after an insured sale: expected {money(before + cash_part):.2f} "
                         f"(opening {before:.2f} + customer share {cash_part:.2f}), got {after_sale:.2f}")

        r = self.give_back(sale, quantity=2)
        self.assertEqual(r.status_code, 200, f"return refused: {r.status_code} {r.text}")
        body = r.json()
        self.assertEqual(money(body["company_part"]), company_part,
                         f"insurer share of the return: expected {company_part:.2f}, got {money(body['company_part']):.2f}")
        after_return = self.expected_cash()
        self.assertEqual(after_return, before,
                         f"expected cash after the return: expected {before:.2f} (back to opening), got {after_return:.2f}")

        statement = self.c.get(f"/api/insurance/companies/{company_id}/statement", headers=self.admin).json()
        outstanding = money(statement["totals"]["outstanding"])
        self.assertEqual(outstanding, 0.0,
                         f"claim outstanding after a full return: expected 0.00, got {outstanding:.2f}")

    def test_credit_return_cancels_the_unpaid_part_and_pays_back_only_cash_collected(self):
        """A credit return pays back the money actually collected and cancels the rest of the debt."""
        customer_id = self.new_customer(name="Debtor", phone="01000000777")
        before = self.expected_cash()
        sale = self.sell(self.dear, method="credit", paid=0, customer_id=customer_id)
        total = money(sale["total_amount"])
        self.assertEqual(self.debt_of(customer_id), total,
                         f"debt after a credit sale: expected {total:.2f}, got {self.debt_of(customer_id):.2f}")

        paid = 68.0
        r = self.c.post(f"/api/customers/{customer_id}/payments", headers=self.admin,
                        json={"amount": paid, "method": "cash", "branch_id": BRANCH, "note": "part payment"})
        self.assertEqual(r.status_code, 200, f"collecting the debt failed: {r.status_code} {r.text}")
        self.assertEqual(self.debt_of(customer_id), money(total - paid),
                         f"debt after collecting {paid:.2f}: expected {money(total - paid):.2f}, "
                         f"got {self.debt_of(customer_id):.2f}")

        r = self.give_back(sale)
        self.assertEqual(r.status_code, 200, f"return refused: {r.status_code} {r.text}")
        body = r.json()
        self.assertEqual(money(body["debt_part"]), money(total - paid),
                         f"debt cancelled by the return: expected {money(total - paid):.2f}, "
                         f"got {money(body['debt_part']):.2f}")
        self.assertEqual(self.debt_of(customer_id), 0.0,
                         f"debt after the return: expected 0.00, got {self.debt_of(customer_id):.2f}")
        got = self.expected_cash()
        self.assertEqual(got, before,
                         f"expected cash after a credit return: expected {before:.2f} "
                         f"(the {paid:.2f} collected came in and went back out), got {got:.2f}")

    def test_cash_debt_payment_needs_an_open_drawer(self):
        """Cash taken for a debt has to land in a drawer, so it is refused when none is open."""
        customer_id = self.new_customer(name="No Drawer", phone="01000000888")
        self.sell(self.cheap, method="credit", paid=0, customer_id=customer_id)
        r = self.close_shift()
        self.assertEqual(r.status_code, 200, f"closing the shift failed: {r.status_code} {r.text}")
        closed_id = self.shift_id
        self.shift_id = None

        r = self.c.post(f"/api/customers/{customer_id}/payments", headers=self.admin,
                        json={"amount": 1, "method": "cash", "branch_id": BRANCH, "note": "no drawer"})
        self.assertEqual(r.status_code, 409,
                         f"cash payment with no open shift: expected 409 shift_required, "
                         f"got {r.status_code} {r.text}")
        self.assertEqual(r.json().get("code"), "shift_required",
                         f"refusal code: expected shift_required, got {r.json().get('code')}")
        self._open_shift()  # tearDown closes something
        self.shift_id = self.shift_id or closed_id

    def test_credit_limit_counts_the_debt_already_owed(self):
        """A credit bill is judged against the customer's existing debt, not against the bill alone."""
        customer_id = self.new_customer(name="Limited", phone="01000000999", limit=300)
        sale = self.sell(self.cheap, method="credit", paid=0, customer_id=customer_id)
        # grow the debt with cheap sales until it is close to the limit
        for _ in range(6):
            self.sell(self.cheap, method="credit", paid=0, customer_id=customer_id)
        debt = self.debt_of(customer_id)
        self.assertGreater(debt, 200, f"setup: expected the debt to pass 200.00, it is {debt:.2f}")
        r = self.c.post("/api/sales", headers=self.admin,
                        json={"branch_id": BRANCH, "customer_id": customer_id, "payment_method": "credit",
                              "items": [{"medicine_id": self.dear["id"], "quantity": 1}], "amount_paid": 0})
        self.assertEqual(r.status_code, 400,
                         f"credit sale over the limit: expected 400, got {r.status_code} {r.text}")
        self.assertEqual(r.json().get("code"), "credit_limit_exceeded",
                         f"refusal code: expected credit_limit_exceeded, got {r.json().get('code')}")
        self.assertIn(f"{debt:.2f}", r.text,
                      f"the refusal must name the debt already owed ({debt:.2f}): {r.text}")

    def test_cash_out_above_the_limit_waits_for_the_owner_then_lands_in_the_drawer(self):
        """Drawer money above the owner's limit does not move until the owner approves it."""
        self._open_shift(as_pharmacist=True)
        self.sell(self.dear)
        before = self.expected_cash()
        r = self.c.post(f"/api/shifts/{self.shift_id}/cash-out", headers=self.pharmacist,
                        json={"category": "utilities", "description": "electricity bill", "amount": 300,
                              "reference_no": "VER-1"})
        self.assertEqual(r.status_code, 200, f"asking for the cash-out failed: {r.status_code} {r.text}")
        body = r.json()
        if not body.get("pending"):
            self.skipTest("cash_out_threshold is disabled in this configuration, so nothing waits for the owner")
        self.assertEqual(money(self.expected_cash()), before,
                         f"expected cash while the request waits: expected {before:.2f} unchanged, "
                         f"got {self.expected_cash():.2f}")

        r = self.c.post(f"/api/cash-out-requests/{body['request_id']}/approve", headers=self.admin, json={"note": "ok"})
        self.assertEqual(r.status_code, 200, f"approving the cash-out failed: {r.status_code} {r.text}")
        after = self.expected_cash()
        self.assertEqual(after, money(before - 300),
                         f"expected cash after the approval: expected {money(before - 300):.2f} "
                         f"({before:.2f} - 300.00), got {after:.2f}")

    def test_pending_cash_out_expires_when_the_shift_closes(self):
        """A payout still waiting at close is expired, and the close sheet says so."""
        self._open_shift(as_pharmacist=True)
        self.sell(self.dear)
        r = self.c.post(f"/api/shifts/{self.shift_id}/cash-out", headers=self.pharmacist,
                        json={"category": "utilities", "description": "water bill", "amount": 300, "reference_no": "VER-2"})
        self.assertEqual(r.status_code, 200, f"asking for the cash-out failed: {r.status_code} {r.text}")
        if not r.json().get("pending"):
            self.skipTest("cash_out_threshold is disabled in this configuration, so nothing waits for the owner")
        request_id = r.json()["request_id"]

        shift_id = self.shift_id
        r = self.close_shift()
        self.assertEqual(r.status_code, 200, f"closing with a pending cash-out failed: {r.status_code} {r.text}")
        self.shift_id = None

        rows = self.sheet(shift_id).get("cash_out_requests") or []
        statuses = {row["id"]: row["status"] for row in rows}
        self.assertEqual(statuses.get(request_id), "expired",
                         f"the pending payout on the close sheet: expected status expired, got {statuses.get(request_id)}")

        r = self.c.post(f"/api/cash-out-requests/{request_id}/approve", headers=self.admin, json={"note": "late"})
        self.assertEqual(r.status_code, 400,
                         f"approving an expired payout: expected 400, got {r.status_code} {r.text}")
        self._open_shift()

    def test_handover_counts_the_drawer_and_keeps_the_total_expected(self):
        """Each handover is counted, and the drawer still expects opening + everything sold."""
        sale = self.sell(self.dear)
        first_total = money(sale["total_amount"])
        at_handover = self.expected_cash()
        self.assertEqual(at_handover, money(OPENING + first_total),
                         f"expected cash at the handover: expected {money(OPENING + first_total):.2f}, "
                         f"got {at_handover:.2f}")
        r = self.c.post(f"/api/shifts/{self.shift_id}/handover", headers=self.admin,
                        json={"to_user_id": self.pharmacist_id, "counted_cash": at_handover,
                              "difference_reason": "", "notes": "handover"})
        self.assertEqual(r.status_code, 200, f"the handover failed: {r.status_code} {r.text}")

        second = self.sell(self.cheap)
        second_total = money(second["total_amount"])
        got = self.expected_cash()
        self.assertEqual(got, money(OPENING + first_total + second_total),
                         f"expected cash after the handover: expected {money(OPENING + first_total + second_total):.2f} "
                         f"(opening {OPENING:.2f} + {first_total:.2f} + {second_total:.2f}), got {got:.2f}")

    def test_a_mixed_refund_is_split_the_same_way_in_the_drawer_the_sheet_and_the_books(self):
        """#2023 — a refund paid back on two rails must read the same in the drawer, the close sheet and the day report."""
        unit = money(self.dear["selling_price"])
        cash_leg, card_leg = 136.0, money(unit * 2 - 136.0)
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": BRANCH, "items": [{"medicine_id": self.dear["id"], "quantity": 2}],
            "payments": [{"method": "cash", "amount": cash_leg}, {"method": "instapay", "amount": card_leg}],
            "amount_paid": money(cash_leg + card_leg)})
        self.assertEqual(r.status_code, 200, f"the split sale failed: {r.status_code} {r.text}")
        sale = r.json()
        self.assertEqual(money(sale["total_amount"]), money(unit * 2),
                         f"the split bill: expected {money(unit * 2):.2f}, got {money(sale['total_amount']):.2f}")

        before_return = self.expected_cash()
        day_before = self.day_returns_by_method()
        r = self.give_back(sale, quantity=1)
        self.assertEqual(r.status_code, 200, f"return refused: {r.status_code} {r.text}")
        body = r.json()
        rails = {k: money(v) for k, v in (body.get("rails") or {}).items()}
        self.assertEqual(rails, {"cash": 68.0, "instapay": 200.0},
                         f"the return's rails: expected {{'cash': 68.00, 'instapay': 200.00}}, got {rails}")

        got = self.expected_cash()
        self.assertEqual(got, money(before_return - 68.0),
                         f"the drawer after the refund: expected {money(before_return - 68.0):.2f} "
                         f"(only the cash leg comes back out), got {got:.2f}")

        fig = self.figures()
        self.assertEqual(money(fig["cash_refunds"]), 68.0,
                         f"the drawer's cash refunds: expected 68.00, got {money(fig['cash_refunds']):.2f}")
        live = {row["method"]: money(row["amount"]) for row in fig["by_method"]}
        self.assertEqual(live, {"cash": 68.0, "instapay": 200.0},
                         f"the shift's rails after the refund: expected {{'cash': 68.00, 'instapay': 200.00}}, got {live}")

        day_after = self.day_returns_by_method()
        delta = {m: money(day_after.get(m, 0) - day_before.get(m, 0))
                 for m in set(day_before) | set(day_after)}
        self.assertEqual(delta, {"cash": 68.0, "instapay": 200.0},
                         f"the day's books on the refund: expected {{'cash': 68.00, 'instapay': 200.00}}, got {delta}")

        shift_id = self.shift_id
        r = self.close_shift()
        self.assertEqual(r.status_code, 200, f"closing failed: {r.status_code} {r.text}")
        self.shift_id = None
        sheet = self.sheet(shift_id)
        self.assertEqual(money(sheet["drawer"]["refunds_cash"]), 68.0,
                         f"the close sheet's cash refunds: expected 68.00, got {money(sheet['drawer']['refunds_cash']):.2f}")
        self.assertEqual(money(sheet["returns"]["cash"]), 68.0,
                         f"the close sheet's returns cash: expected 68.00, got {money(sheet['returns']['cash']):.2f}")

    # ================= red today: rules written down, still broken =================
    @unittest.expectedFailure
    def test_close_sheet_after_a_handover_adds_up(self):
        """#2020 — the printed drawer block must reconstruct the expected cash: opening + sales - refunds - expenses."""
        sale = self.sell(self.dear)
        at_handover = self.expected_cash()
        r = self.c.post(f"/api/shifts/{self.shift_id}/handover", headers=self.admin,
                        json={"to_user_id": self.pharmacist_id, "counted_cash": at_handover,
                              "difference_reason": "", "notes": "handover"})
        self.assertEqual(r.status_code, 200, f"the handover failed: {r.status_code} {r.text}")
        self.sell(self.cheap)

        shift_id = self.shift_id
        expected = self.expected_cash()
        r = self.close_shift(counted=expected)
        self.assertEqual(r.status_code, 200, f"closing failed: {r.status_code} {r.text}")
        self.shift_id = None

        drawer = self.sheet(shift_id)["drawer"]
        rebuilt = money(drawer["opening"] + drawer["cash_sales"] + drawer["other_cash_in"]
                        - drawer["refunds_cash"] - drawer["expenses_cash"] - drawer["supplier_cash"]
                        - drawer["statutory_cash"])
        self.assertEqual(rebuilt, money(drawer["expected"]),
                         f"#2020 the close sheet does not add up: opening {drawer['opening']:.2f} + "
                         f"cash_sales {drawer['cash_sales']:.2f} - refunds {drawer['refunds_cash']:.2f} "
                         f"- expenses {drawer['expenses_cash']:.2f} = {rebuilt:.2f}, but the sheet expects "
                         f"{money(drawer['expected']):.2f}")
        self._open_shift()

    @unittest.expectedFailure
    def test_a_short_handover_reaches_the_close_sheet(self):
        """#2020 — cash short at a handover must not read as a balanced drawer on the printed close."""
        sale = self.sell(self.dear)
        at_handover = self.expected_cash()
        short = money(at_handover - 18)
        r = self.c.post(f"/api/shifts/{self.shift_id}/handover", headers=self.admin,
                        json={"to_user_id": self.pharmacist_id, "counted_cash": short,
                              "difference_reason": "18.00 short at the count", "notes": "handover"})
        self.assertEqual(r.status_code, 200, f"the handover failed: {r.status_code} {r.text}")

        shift_id = self.shift_id
        expected = self.expected_cash()
        r = self.close_shift(counted=expected)
        self.assertEqual(r.status_code, 200, f"closing failed: {r.status_code} {r.text}")
        self.shift_id = None

        sheet = self.sheet(shift_id)
        handovers = sheet.get("handovers") or []
        self.assertTrue(handovers,
                        f"#2020 the close sheet carries no handover row, so the 18.00 lost at the count is invisible: "
                        f"difference on the sheet reads {money(sheet.get('difference')):.2f}")
        self.assertEqual(money(handovers[0]["difference"]), -18.0,
                         f"the handover difference on the sheet: expected -18.00, "
                         f"got {money(handovers[0].get('difference')):.2f}")
        self._open_shift()

    @unittest.expectedFailure
    def test_a_reopened_shift_restarts_from_the_last_count(self):
        """#2028 — after a reopen the drawer starts at the count it was closed on, so the money already counted and taken is not expected again."""
        first = self.sell(self.dear)
        counted = self.expected_cash()
        self.assertEqual(counted, money(OPENING + money(first["total_amount"])),
                         f"setup: the drawer before the first close: expected "
                         f"{money(OPENING + money(first['total_amount'])):.2f}, got {counted:.2f}")
        r = self.close_shift(counted=counted)
        self.assertEqual(r.status_code, 200, f"the first close failed: {r.status_code} {r.text}")
        shift_id = self.shift_id
        self.shift_id = None

        # the counted drawer went to the safe, then the owner opened the shift again to finish the paperwork
        r = self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.admin, json={"reason": "verified rule"})
        self.assertEqual(r.status_code, 200, f"reopening failed: {r.status_code} {r.text}")
        self.shift_id = shift_id
        second = self.sell(self.cheap)  # the only money physically in the drawer now
        in_the_drawer = money(second["total_amount"])

        r = self.close_shift(counted=in_the_drawer)
        self.assertEqual(r.status_code, 200, f"the second close failed: {r.status_code} {r.text}")
        self.shift_id = None
        got = money(r.json()["difference"])
        self.assertEqual(got, 0.0,
                         f"#2028 the second close after a reopen: expected 0.00 "
                         f"(the {counted:.2f} was counted and taken at the first close), got {got:.2f}")
        drawer = self.sheet(shift_id)["drawer"]
        self.assertEqual(money(drawer["opening"]), counted,
                         f"#2028 the drawer's opening line after a reopen: expected {counted:.2f} "
                         f"(the count it was closed on), got {money(drawer['opening']):.2f}")

    @unittest.expectedFailure
    def test_a_pending_return_is_visible_on_the_close_sheet(self):
        """#2013 — a shift holding a return that still owes the customer must not close as if nothing is owed."""
        self._open_shift(as_pharmacist=True)  # above the limit only a non-owner's return waits for the owner
        self.sell(self.dear)
        before = self.expected_cash()
        sale = self.sell(self.dear)
        r = self.give_back(sale, headers=self.pharmacist)
        self.assertEqual(r.status_code, 200, f"return refused: {r.status_code} {r.text}")
        if not r.json().get("pending"):
            self.skipTest("cash_out_threshold is disabled, so the return paid out instead of waiting")

        shift_id = self.shift_id
        r = self.close_shift(counted=before + money(sale["total_amount"]))
        self.assertEqual(r.status_code, 409,
                         f"#2013 closing a shift with a pending return: expected 409 (or a written reason), "
                         f"got {r.status_code} {r.text}")
        self.shift_id = None


if __name__ == "__main__":
    unittest.main()
