"""Shifts and drawers, security angle: who may do what, branch isolation, blind-count leaks, cash-out approvals.

Each test is one row of the permission matrix. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shsec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'shsec.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"), "shift": ("shift", "shift123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123"), "delivery": ("delivery", "deliver123")}
OTHER = {"other_ph": ("pharmacist", "other_ph"), "nobranch": ("pharmacist", "nobranch")}


class ShiftSecurityMatrix(unittest.TestCase):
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
            main = db.query(Branch).filter(Branch.is_main == True).first()  # noqa: E712
            cls.main_id = main.id
            other = db.query(Branch).filter(Branch.id != main.id).first()
            cls.other_id = other.id
            for key, (role, uname) in OTHER.items():
                db.add(User(username=uname, full_name_en=uname, full_name_ar=uname, password_hash=hash_password("Passw0rd!x"),
                            role=role, branch_id=None if key == "nobranch" else other.id, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.uid = {}, {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.uid[role] = r.json()["user"]["id"]
        for key, (_r, u) in OTHER.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": "Passw0rd!x"})
            cls.h[key] = {"Authorization": f"Bearer {r.json()['access_token']}"} if r.status_code == 200 else {}
            cls.uid[key] = r.json().get("user", {}).get("id") if r.status_code == 200 else None

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def reset(self):
        db = SessionLocal()
        try:
            from app.models import CashOutRequest, Expense, ShiftCorrection, ShiftHandover
            db.query(ShiftHandover).delete()
            db.query(ShiftCorrection).delete()
            db.query(CashOutRequest).delete()
            db.query(Expense).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            from app.models import Register
            db.query(Register).filter(Register.name == "Second").delete()
            db.commit()
        finally:
            db.close()

    def open(self, role="pharmacist", members=(), cash=100):
        r = self.call(role, "POST", "/api/shifts/open", {"opening_cash": cash, "member_ids": [self.uid[m] for m in members]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    # ---- who may do what -------------------------------------------------------------------------------
    def test_owner_only_endpoints(self):
        self.reset()
        sid = self.open()
        self.assertEqual(self.call("pharmacist", "POST", "/api/registers", {"name": "Second"}).status_code, 403)
        self.assertEqual(self.call("admin", "POST", "/api/registers", {"name": "Second"}).status_code, 200)
        r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        # pharmacists print the redacted staff summary; reopen and corrections stay owner-only for them
        self.assertEqual(self.call("pharmacist", "GET", f"/api/shifts/{sid}/summary").status_code, 200)
        for role in ("assistant", "delivery", "cashier"):
            self.assertEqual(self.call(role, "GET", f"/api/shifts/{sid}/summary").status_code, 403, role)
        for role in ("pharmacist", "assistant", "delivery", "cashier"):
            self.assertEqual(self.call(role, "POST", f"/api/shifts/{sid}/reopen", {"reason": "because"}).status_code, 403, role)
            self.assertEqual(self.call(role, "POST", f"/api/shifts/{sid}/corrections",
                                       {"adjustment_amount": 5, "reason": "cheat"}).status_code, 403, role)
        self.assertEqual(self.call("assistant", "GET", f"/api/shifts/{sid}/corrections").status_code, 403)

    def test_assistant_and_delivery_cannot_take_cash_out(self):
        self.reset()
        sid = self.open(members=("assistant",))
        for role in ("assistant", "delivery"):
            r = self.call(role, "POST", f"/api/shifts/{sid}/cash-out", {"description": "electricity", "amount": 10})
            self.assertEqual(r.status_code, 403, role)

    def test_cash_out_approval_chain(self):
        self.reset()
        sid = self.open()
        r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "big payout", "amount": 5000})
        self.assertTrue(r.json().get("pending"), r.text)
        rid = r.json()["request_id"]
        for role in ("pharmacist", "assistant", "shift"):
            self.assertEqual(self.call(role, "POST", f"/api/cash-out-requests/{rid}/approve").status_code, 403, role)
            self.assertEqual(self.call(role, "POST", f"/api/cash-out-requests/{rid}/reject", {"note": "nope"}).status_code, 403, role)
        # another person cannot cancel somebody else's request
        self.assertEqual(self.call("shift", "DELETE", f"/api/cash-out-requests/{rid}").status_code, 403)
        # nobody can approve it from another branch either, owner excepted
        self.assertIn(self.call("other_ph", "POST", f"/api/cash-out-requests/{rid}/approve").status_code, (403, 404))
        self.assertEqual(self.call("admin", "POST", f"/api/cash-out-requests/{rid}/approve").status_code, 200)
        self.assertEqual(self.call("admin", "POST", f"/api/cash-out-requests/{rid}/approve").status_code, 400)
        self.assertEqual(self.call("admin", "POST", f"/api/cash-out-requests/{rid}/reject", {"note": "late one"}).status_code, 400)

    def test_cash_out_limit_cannot_be_split(self):
        self.reset()
        sid = self.open()
        a = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "part one", "amount": 150}).json()
        self.assertNotIn("pending", a)
        b = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "part two", "amount": 150}).json()
        self.assertTrue(b.get("pending"), b)

    def test_request_cannot_be_approved_after_close(self):
        self.reset()
        sid = self.open()
        rid = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "big payout", "amount": 5000}).json()["request_id"]
        self.assertEqual(self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 100}).status_code, 200)
        self.assertEqual(self.call("admin", "POST", f"/api/cash-out-requests/{rid}/approve").status_code, 400)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "after close", "amount": 5}).status_code, 400)

    def test_void_rules(self):
        self.reset()
        sid = self.open(members=("shift",))
        eid = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "water bill", "amount": 50}).json()["id"]
        self.assertEqual(self.call("shift", "DELETE", f"/api/shifts/{sid}/cash-out/{eid}").status_code, 403)
        self.assertEqual(self.call("assistant", "DELETE", f"/api/shifts/{sid}/cash-out/{eid}").status_code, 403)
        self.assertIn(self.call("other_ph", "DELETE", f"/api/shifts/{sid}/cash-out/{eid}").status_code, (403, 404))
        self.assertEqual(self.call("pharmacist", "DELETE", f"/api/shifts/{sid}/cash-out/{eid}").status_code, 200)

    def test_void_forbidden_after_close(self):
        self.reset()
        sid = self.open()
        eid = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "water bill", "amount": 50}).json()["id"]
        self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 50, "difference_reason": "bill"})
        for role in ("pharmacist", "admin"):
            self.assertEqual(self.call(role, "DELETE", f"/api/shifts/{sid}/cash-out/{eid}").status_code, 400, role)

    # ---- branch isolation ------------------------------------------------------------------------------
    def test_other_branch_and_unlinked_users_are_shut_out(self):
        self.reset()
        sid = self.open(members=("assistant",))
        eid = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "water bill", "amount": 50}).json()["id"]
        for who in ("other_ph", "nobranch"):
            for method, path, body in (
                ("POST", f"/api/shifts/{sid}/close", {"counted_cash": 1}),
                ("POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.uid["shift"], "counted_cash": 1}),
                ("POST", f"/api/shifts/{sid}/cash-out", {"description": "steal it", "amount": 5}),
                ("DELETE", f"/api/shifts/{sid}/cash-out/{eid}", None),
                ("GET", f"/api/shifts/{sid}/cash-out-requests", None),
                ("GET", f"/api/shifts/{sid}/corrections", None),
            ):
                r = self.call(who, method, path, body)
                self.assertIn(r.status_code, (403, 404), f"{who} {method} {path} -> {r.status_code} {r.text[:120]}")
        # a listing never shows the other branch
        r = self.call("other_ph", "GET", "/api/shifts")
        if r.status_code == 200:
            self.assertTrue(all(s["branch_id"] == self.other_id for s in r.json()))
        r = self.call("other_ph", "GET", f"/api/shifts?branch_id={self.main_id}")
        self.assertTrue(r.status_code == 403 or all(s["branch_id"] == self.other_id for s in r.json()))
        self.assertEqual(self.call("other_ph", "POST", "/api/shifts/open",
                                   {"opening_cash": 1, "branch_id": self.main_id}).status_code, 403)
        # the shift is untouched
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Shift).get(sid).status, "open")
        finally:
            db.close()

    # ---- blind count -----------------------------------------------------------------------------------
    BLIND = ("expected_cash", "cash_sales", "cash_refunds", "cash_expenses", "cash_supplier_payments",
             "cash_debt_collections", "cash_delivery_remittances")

    def test_pharmacist_sees_no_cash_figures_on_open_shift(self):
        self.reset()
        sid = self.open("admin", members=("pharmacist",))
        r = self.call("pharmacist", "GET", "/api/shifts/current")
        shift = r.json()["shift"]
        for k in ("opening_cash", "expected_cash", "counted_cash", "difference", "by_person"):
            self.assertNotIn(k, shift, k)
        for k in self.BLIND:
            self.assertNotIn(k, shift.get("figures", {}), k)
        self.assertEqual(shift["id"], sid)

    def test_assistant_gets_no_figures_and_blind_handover_and_close(self):
        self.reset()
        sid = self.open("admin", members=("assistant", "pharmacist"), cash=100)
        shift = self.call("assistant", "GET", "/api/shifts/current").json()["shift"]
        self.assertNotIn("figures", shift)
        self.assertNotIn("opening_cash", shift)
        r = self.call("admin", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.uid["assistant"], "counted_cash": 90, "difference_reason": "short"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("assistant", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.uid["pharmacist"], "counted_cash": 77, "difference_reason": "x y z"})
        self.assertEqual(r.status_code, 200, r.text)
        for k in ("expected_cash", "difference", "figures", "counted_cash"):
            self.assertNotIn(k, r.json(), k)
        r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 12, "difference_reason": "count"})
        self.assertEqual(r.status_code, 200, r.text)
        for k in ("expected_cash", "difference", "opening_cash"):
            self.assertNotIn(k, r.json(), k)
            self.assertNotIn(k, r.json()["slip"], k)
        # the closer's slip must not carry the cash legs either
        for k in ("cash_sales", "cash_refunds", "by_person", "cash_out_requests"):
            self.assertNotIn(k, r.json()["slip"], k)

    def test_cash_out_requests_visible_only_to_requester_and_owner(self):
        self.reset()
        sid = self.open(members=("shift",))
        self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "big payout", "amount": 5000})
        self.assertEqual(self.call("shift", "GET", f"/api/shifts/{sid}/cash-out-requests").json(), [])
        self.assertEqual(len(self.call("pharmacist", "GET", f"/api/shifts/{sid}/cash-out-requests").json()), 1)
        self.assertEqual(len(self.call("admin", "GET", f"/api/shifts/{sid}/cash-out-requests").json()), 1)

    # ---- handover rules --------------------------------------------------------------------------------
    def test_handover_only_by_responsible_person(self):
        self.reset()
        sid = self.open(members=("shift",))
        r = self.call("shift", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.uid["pharmacist"], "counted_cash": 100})
        self.assertEqual(r.status_code, 403, r.text)
        r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.uid["pharmacist"], "counted_cash": 100})
        self.assertEqual(r.status_code, 400)
        r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": self.uid["other_ph"], "counted_cash": 100})
        self.assertEqual(r.status_code, 400, "cannot hand the drawer to another branch's user")

    def test_deactivated_user_cannot_open_or_receive(self):
        self.reset()
        db = SessionLocal()
        try:
            db.query(User).filter(User.id == self.uid["cashier"]).update({"is_active": False})
            db.commit()
        finally:
            db.close()
        try:
            self.assertEqual(self.call("pharmacist", "POST", "/api/shifts/open",
                                       {"opening_cash": 1, "member_ids": [self.uid["cashier"]]}).status_code, 400)
        finally:
            db = SessionLocal()
            db.query(User).filter(User.id == self.uid["cashier"]).update({"is_active": True})
            db.commit()
            db.close()

    def test_negative_and_garbage_money_rejected(self):
        self.reset()
        for bad in (-1, "abc", float("nan")):
            try:
                r = self.call("pharmacist", "POST", "/api/shifts/open", {"opening_cash": bad})
            except ValueError:
                continue
            self.assertIn(r.status_code, (400, 422), f"opening_cash={bad}")
        sid = self.open()
        for bad in (-5, "x"):
            r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": bad})
            self.assertIn(r.status_code, (400, 422), f"counted_cash={bad}")
        r = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "neg", "amount": -5})
        self.assertIn(r.status_code, (400, 422))

    def test_anonymous_access_refused(self):
        for method, path in (("GET", "/api/shifts"), ("GET", "/api/shifts/current"), ("POST", "/api/shifts/open"),
                             ("GET", "/api/registers"), ("POST", "/api/cash-out-requests/1/approve")):
            self.assertIn(self.c.request(method, path, json={}).status_code, (401, 403), path)

    # ---- per-employee overrides ------------------------------------------------------------------------
    def set_override(self, role, allow=None, deny=None):
        db = SessionLocal()
        try:
            db.query(User).filter(User.id == self.uid[role]).update({"perm_allow": allow, "perm_deny": deny})
            db.commit()
        finally:
            db.close()

    def test_deny_close_shift_override_blocks_open_close_handover(self):
        self.reset()
        sid = self.open("admin", members=("pharmacist",))
        self.set_override("pharmacist", deny='["close_shift"]')
        try:
            self.assertEqual(self.call("pharmacist", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 100}).status_code, 403)
            self.assertEqual(self.call("pharmacist", "POST", f"/api/shifts/{sid}/handover",
                                       {"to_user_id": self.uid["shift"], "counted_cash": 100}).status_code, 403)
            self.assertEqual(self.call("pharmacist", "POST", "/api/shifts/open", {"opening_cash": 1}).status_code, 403)
        finally:
            self.set_override("pharmacist")

    def test_approved_payout_cannot_be_voided_by_the_requester(self):
        """Once the owner approved a payout above the limit, the person who asked cannot silently delete it."""
        self.reset()
        sid = self.open()
        rid = self.call("pharmacist", "POST", f"/api/shifts/{sid}/cash-out", {"description": "big payout", "amount": 5000}).json()["request_id"]
        eid = self.call("admin", "POST", f"/api/cash-out-requests/{rid}/approve").json()["expense_id"]
        r = self.call("pharmacist", "DELETE", f"/api/shifts/{sid}/cash-out/{eid}")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.call("admin", "DELETE", f"/api/shifts/{sid}/cash-out/{eid}").status_code, 200)


if __name__ == "__main__":
    unittest.main()
