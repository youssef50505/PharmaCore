"""Shift and drawer edge/negative cases: validation bounds, double open, concurrent close,
cross-branch guards, negative drawer cash, and remittance across a close. Isolated DB."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shift_edge_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'se.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AuditLog, Branch, CashOutRequest, Customer, DeliveryRemittance, Driver, Expense,
    Medicine, Register, Shift, ShiftMember, User,
)
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ShiftEdgeNegativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {
            "admin": ("admin", "admin123"),          # owner, main branch
            "shift": ("shift", "shift123"),          # pharmacist, main branch
            "inventory": ("inventory", "inv123"),    # pharmacist, Maadi branch
        })
        db = SessionLocal()
        try:
            cls.main_branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            inv = db.query(User).filter(User.username == "inventory").first()
            cls.other_branch = inv.branch_id
            cls.assistant_id = db.query(User).filter(User.username == "assistant").first().id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for model in (DeliveryRemittance, CashOutRequest, ShiftMember):
                db.query(model).delete()
            db.query(Expense).filter(Expense.shift_id.isnot(None)).delete()
            db.query(Shift).delete()
            db.query(Register).filter(Register.name != "Main").delete()  # drawers a test added
            db.commit()
        finally:
            db.close()

    # -- helpers -------------------------------------------------------------
    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def open_shift(self, role="admin", opening=100, register_id=None, branch_id=None, member_ids=None):
        body = {"opening_cash": opening}
        if register_id:
            body["register_id"] = register_id
        if branch_id:
            body["branch_id"] = branch_id
        if member_ids:
            body["member_ids"] = member_ids
        r = self.call(role, "POST", "/api/shifts/open", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def close_shift(self, sid, counted, reason="", role="admin"):
        return self.call(role, "POST", f"/api/shifts/{sid}/close",
                         {"counted_cash": counted, "difference_reason": reason,
                          "close_reason": "the owner counted the till"})

    def main_register_id(self):
        regs = self.call("admin", "GET", "/api/registers").json()
        return next(r["id"] for r in regs if r["branch_id"] == self.main_branch and r["name"] == "Main")

    # -- validation bounds ----------------------------------------------------
    def test_open_rejects_negative_and_huge_opening_cash(self):
        self.assertEqual(self.call("admin", "POST", "/api/shifts/open", {"opening_cash": -1}).status_code, 422)
        self.assertEqual(self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 1e15}).status_code, 422)
        self.assertEqual(self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 100_000_001}).status_code, 422)
        # the configured ceiling itself is still a legal opening float
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 100_000_000})
        self.assertEqual(r.status_code, 200, r.text)

    def test_cash_out_amount_edges(self):
        sid = self.open_shift()
        # rounds down to zero: a fraction of a piastre is not a payout
        r = self.call("shift", "POST", f"/api/shifts/{sid}/cash-out",
                      {"category": "other", "description": "tiny amount", "amount": 0.004})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "amount_too_small")
        # schema bounds
        for bad in (0, -5, 1_000_001):
            r = self.call("shift", "POST", f"/api/shifts/{sid}/cash-out",
                          {"category": "other", "description": "out of range", "amount": bad})
            self.assertEqual(r.status_code, 422, (bad, r.text))

    # -- double open / reopen races -------------------------------------------
    def test_second_shift_on_the_same_drawer_is_refused(self):
        reg = self.main_register_id()
        r = self.call("admin", "POST", "/api/registers", {"name": "Counter 2"})
        self.assertEqual(r.status_code, 200, r.text)
        second = r.json()["id"]
        self.open_shift("admin", 100, register_id=reg)
        r = self.call("shift", "POST", "/api/shifts/open", {"opening_cash": 50, "register_id": reg})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "shift_already_open")
        # the other drawer is free, so the same person can work there
        r = self.call("shift", "POST", "/api/shifts/open", {"opening_cash": 50, "register_id": second})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["register_id"], second)

    def test_reopen_is_refused_while_the_drawer_is_busy(self):
        reg = self.main_register_id()
        first = self.open_shift("admin", 100, register_id=reg)
        self.assertEqual(self.close_shift(first, 100).status_code, 200)
        second = self.open_shift("shift", 0, register_id=reg)
        r = self.call("admin", "POST", f"/api/shifts/{first}/reopen", {"reason": "counted wrong, recount"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "shift_already_open")
        # once the drawer is free the reopen goes through
        self.assertEqual(self.close_shift(second, 0).status_code, 200)
        r = self.call("admin", "POST", f"/api/shifts/{first}/reopen", {"reason": "counted wrong, recount"})
        self.assertEqual(r.status_code, 200, r.text)

    # -- concurrent close -------------------------------------------------------
    def test_concurrent_close_leaves_one_winner(self):
        # both closers hold the drawer, so the race is between two legitimate closes and not an authorization refusal
        other = self.call("shift", "GET", "/api/auth/me").json()["id"]
        sid = self.open_shift("admin", 100, member_ids=[other])
        results = {}

        def close_as(role, counted):
            results[role] = self.close_shift(sid, counted, role=role).status_code

        t1 = threading.Thread(target=close_as, args=("admin", 100))
        t2 = threading.Thread(target=close_as, args=("shift", 100))
        t1.start(); t2.start(); t1.join(); t2.join()
        self.assertEqual(sorted(results.values()), [200, 400], results)
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == sid).first()
            self.assertEqual(shift.status, "closed")
            self.assertAlmostEqual(float(shift.counted_cash), 100.0, places=2)
            closed = db.query(AuditLog).filter(AuditLog.action == "SHIFT_CLOSED", AuditLog.entity_id == str(sid)).count()
            self.assertEqual(closed, 1)
        finally:
            db.close()

    def test_concurrent_identical_close_is_a_double_click(self):
        sid = self.open_shift("admin", 100)
        results = []

        def close_again():
            results.append(self.close_shift(sid, 100, role="admin").status_code)

        threads = [threading.Thread(target=close_again) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [200, 200], results)

    # -- cross-branch guards ----------------------------------------------------
    def test_staff_cannot_touch_another_branchs_shift(self):
        sid = self.open_shift("admin", 100, branch_id=self.main_branch)
        for method, path, body in (
            ("POST", f"/api/shifts/{sid}/close", {"counted_cash": 100}),
            ("POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.assistant_id, "counted_cash": 100}),
            ("POST", f"/api/shifts/{sid}/cash-out", {"category": "utilities", "description": "electricity", "amount": 10}),
        ):
            r = self.call("inventory", method, path, body)
            self.assertEqual(r.status_code, 403, (method, path, r.text))
            self.assertEqual(r.json()["code"], "shift_wrong_branch", (method, path, r.text))
        r = self.call("inventory", "GET", f"/api/shifts/{sid}/corrections")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "shift_wrong_branch")
        # the other branch's list and current view never show the main branch's open shift
        listed = self.call("inventory", "GET", "/api/shifts").json()
        self.assertNotIn(sid, [s["id"] for s in listed])
        self.assertTrue(all(s["branch_id"] == self.other_branch for s in listed))
        # asking for another branch's current shift is refused outright; his own view is his branch
        r = self.call("inventory", "GET", f"/api/shifts/current?branch_id={self.main_branch}")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "branch_forbidden")
        current = self.call("inventory", "GET", "/api/shifts/current").json()
        self.assertEqual(current["branch_id"], self.other_branch)

    def test_branch_bound_staff_cannot_open_in_another_branch(self):
        r = self.call("inventory", "POST", "/api/shifts/open",
                      {"opening_cash": 10, "branch_id": self.main_branch})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "branch_forbidden")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Shift).count(), 0)  # the refused request opened nothing
        finally:
            db.close()

    # -- negative drawer cash ----------------------------------------------------
    def test_identical_cash_outs_on_two_drawers_are_both_recorded(self):
        """The double-click guard must not swallow a real payment on the OTHER drawer of the same branch."""
        reg = self.main_register_id()
        r = self.call("admin", "POST", "/api/registers", {"name": "Counter 2"})
        self.assertEqual(r.status_code, 200, r.text)
        second_reg = r.json()["id"]
        first = self.open_shift("admin", 500, register_id=reg)
        second = self.open_shift("shift", 500, register_id=second_reg)
        body = {"category": "utilities", "description": "two identical receipts", "amount": 120, "reference_no": "R-9"}
        a = self.call("admin", "POST", f"/api/shifts/{first}/cash-out", body)
        b = self.call("admin", "POST", f"/api/shifts/{second}/cash-out", dict(body))
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(b.status_code, 200, b.text)
        self.assertNotEqual(a.json()["id"], b.json()["id"])  # each drawer got its own expense
        self.assertTrue(any(c["amount"] == 120 for c in b.json()["cash_outs"]))
        # each drawer closes exactly when its own payout is counted
        self.assertEqual(self.close_shift(first, 500 - 120).status_code, 200)
        self.assertEqual(self.close_shift(second, 500 - 120).status_code, 200)

    # -- negative drawer cash ----------------------------------------------------
    def test_the_drawer_may_go_negative_and_the_close_shows_it(self):
        sid = self.open_shift("admin", 100)
        r = self.call("admin", "POST", f"/api/shifts/{sid}/cash-out",
                      {"category": "utilities", "description": "generator diesel", "amount": 150})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.close_shift(sid, 0, "paid more out than the drawer held")
        self.assertEqual(r.status_code, 200, r.text)
        summary = self.call("admin", "GET", f"/api/shifts/{sid}/summary").json()
        slip = summary.get("shift", summary)
        self.assertAlmostEqual(float(slip["expected_cash"]), -50.0, places=2)
        self.assertAlmostEqual(float(slip["difference"]), 50.0, places=2)

    # -- open invoices at close: door cash outlives its shift --------------------
    def test_door_cash_collected_after_the_close_enters_the_next_drawer(self):
        db = SessionLocal()
        try:
            med_id = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                               Medicine.controlled_class == "").first().id
            drv_user = User(username="drv_edge", full_name_en="Driver", full_name_ar="سائق",
                            password_hash=hash_password("pw12345678"), role="delivery",
                            branch_id=self.main_branch, is_active=True)
            db.add(drv_user)
            db.flush()
            driver = Driver(name="drv_edge", phone="01000000077", user_id=drv_user.id, is_active=True)
            customer = Customer(name_en="Door payer", name_ar="دافع", phone="01000000066")
            db.add_all([driver, customer])
            db.commit()
            driver_id = driver.id
        finally:
            db.close()
        first = self.open_shift("admin", 1000, branch_id=self.main_branch)
        order = {"branch_id": self.main_branch, "payment_method": "cash", "amount_paid": 0,
                 "order_type": "delivery", "driver_id": driver_id, "customer_address": "12 Nile St",
                 "collect_at_door": True, "items": [{"medicine_id": med_id, "quantity": 2}]}
        sale = self.call("admin", "POST", "/api/sales", order)
        self.assertEqual(sale.status_code, 200, sale.text)
        sale_id = sale.json()["id"]
        total = float(sale.json()["total_amount"])
        self.assertEqual(self.call("admin", "POST", f"/api/sales/{sale_id}/delivery/start").status_code, 200)
        r = self.call("admin", "POST", f"/api/sales/{sale_id}/delivery/deliver", {"collected_amount": total})
        self.assertEqual(r.status_code, 200, r.text)
        # the driver is still holding the cash: the first shift closes clean without it
        self.assertEqual(self.close_shift(first, 1000).status_code, 200)
        # with no drawer open the money cannot be taken: it is never recorded against a dead shift
        r = self.call("admin", "POST", f"/api/sales/{sale_id}/delivery/remit", {"amount": total})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "shift_required")
        # the next open drawer takes it, and counting it closes that shift exactly
        second = self.open_shift("admin", 500, branch_id=self.main_branch)
        r = self.call("admin", "POST", f"/api/sales/{sale_id}/delivery/remit", {"amount": total})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.close_shift(second, 500 + total)
        self.assertEqual(r.status_code, 200, r.text)
        summary = self.call("admin", "GET", f"/api/shifts/{second}/summary").json()
        slip = summary.get("shift", summary)
        self.assertAlmostEqual(float(slip["difference"]), 0.0, places=2)


if __name__ == "__main__":
    unittest.main()
